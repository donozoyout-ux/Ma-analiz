"""Run a bounded Bundesliga rehearsal on isolated PostgreSQL and in-memory output."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import date, datetime, timezone
import json
import os
import re

from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.analysis.result_verification import team_key
from app.api.r2_daily_bulletin import read_day
from app.core.config import Settings
from app.jobs import daily_analysis_worker as analysis
from app.jobs.bundesliga_pipeline import check_pipeline_safety_gates, run_bundesliga_ingest_pipeline
from app.jobs.european_league_r2 import source_versions
from app.jobs.verified_daily_archive import (
    BUCKET, LEAGUE, MAX_MATCHES, SEASON, _day_bounds, plan_verified_finals, rehearse_verified_archive,
)
from app.models import ActiveMatch, MatchResult
from app.providers.identity import lock_id
from app.providers.openligadb import ISTANBUL, LICENCE, OpenLigaDBProvider
from app.providers.result_sources import score, utc
from app.storage.r2 import InMemoryObjectStore, R2ObjectStore

MAX_SOURCE_READS = 300
STATS_FIELDS = ("corners", "yellow_cards", "red_cards", "handicap", "opening_odds", "closing_odds")
TECHNICAL_FIELDS = {"Corner Kicks": "corners", "Yellow Cards": "yellow_cards", "Red Cards": "red_cards"}
# Reviewed Bundesliga name equivalence from the #132 fixture pilot.
TEAM_ALIASES = {"tsg hoffenheim": "tsg 1899 hoffenheim"}


def now_utc():
    return datetime.now(timezone.utc)


def isolated_url(value):
    url = make_url(value)
    if (url.get_backend_name() != "postgresql" or url.host not in {"127.0.0.1", "::1"}
            or not str(url.database).endswith("_test") or url.query):
        raise PermissionError("ISOLATED_POSTGRES_REQUIRED")
    return url


@contextmanager
def daily_lock(engine, day):
    # Session-level lock survives the ingest commit and is released on process exit.
    key = lock_id(f"v46:{LEAGUE}:{day}")
    with engine.connect() as conn:
        held = conn.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": key})
        try:
            yield held
        finally:
            if held:
                conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})


def ordered_pair(row):
    names = (team_key("", row[side]) for side in ("home_team", "away_team"))
    return tuple(TEAM_ALIASES.get(name, name) for name in names)


def verified_source(row, match, result, day, now):
    proof = row.get("archive_receipt", {})
    seen = utc(proof.get("observed_at"))
    allowed = source_versions(LEAGUE, SEASON)
    if (row.get("league") != LEAGUE or row.get("season") != SEASON or row.get("date") != day.isoformat()
            or row.get("verification") != "SOURCE_REPORTED" or row.get("status") != "FINISHED"
            or not isinstance(row.get("source_match_id"), str) or not row["source_match_id"]
            or seen is None or not match.start_time < seen <= now
            or not any((p.url, p.revision, p.licence, p.licence_url) == (
                proof.get("source_url"), proof.get("revision"), proof.get("licence"), proof.get("licence_url"))
                for p in allowed)
            or proof.get("licence") != "CC0-1.0"
            or any(not re.fullmatch(r"[a-f0-9]{64}", str(proof.get(k))) for k in (
                "raw_sha256", "manifest_sha256", "parquet_sha256"))):
        return "FINAL_NOT_INDEPENDENTLY_VERIFIED", None
    peer_score = row.get("regulation")
    if not isinstance(peer_score, (list, tuple)) or len(peer_score) != 2 or score(*peer_score) is None:
        return "FINAL_NOT_INDEPENDENTLY_VERIFIED", None
    matched_score = [result.home_score, result.away_score]
    if list(peer_score) != matched_score:
        return "FINAL_SCORE_CONFLICT", None
    primary = match.source_observed_at
    if (primary is None or not match.start_time < primary <= now
            or not re.fullmatch(r"[a-f0-9]{64}", str(match.source_sha256))):
        return "FINAL_NOT_INDEPENDENTLY_VERIFIED", None
    teams = {"home_team": match.home_team, "away_team": match.away_team, "score": matched_score, "status": "FINAL"}
    verified = max(primary, seen)
    return "FINAL_VERIFIED", {
        "match_id": str(match.id), "kickoff": match.start_time.astimezone(timezone.utc).isoformat(),
        "verified_at": verified.astimezone(timezone.utc).isoformat(), **teams,
        "sources": [
            {**teams, "provider": "openligadb", "source_match_id": match.provider_match_id,
             "source_url": "https://api.openligadb.de/getmatchdata/bl1/2026", "licence": LICENCE,
             "observed_at": primary.isoformat(), "source_sha256": match.source_sha256},
            {**teams, "provider": "openfootball", "source_match_id": row["source_match_id"],
             "source_url": proof["source_url"], "licence": proof["licence"], "observed_at": seen.isoformat(),
             "source_sha256": proof["raw_sha256"], "archive_receipt": proof},
        ],
    }


def reconcile(session, rows, candidates, day, now):
    outcomes = []
    for match, result in rows:
        if match.status != "FINISHED" or result is None or now <= match.start_time:
            continue
        pair = ordered_pair({"home_team": match.home_team, "away_team": match.away_team})
        peers = [row for row in candidates if ordered_pair(row) == pair]
        status, receipt = (verified_source(peers[0], match, result, day, now) if len(peers) == 1
                           else ("FINAL_NOT_INDEPENDENTLY_VERIFIED", None))
        if receipt and result.verification_receipt is None:
            result.status = "FINAL"
            result.verified_at = utc(receipt["verified_at"])
            result.verification_receipt = receipt
        outcomes.append({"match_id": str(match.id), "provider_match_id": match.provider_match_id, "status": status})
    return outcomes


def run(day, engine, source, *, settings, output, provider=None, clock=now_utc):
    """Ingest, reconcile, and rebuild a verified archive without any production writer."""
    isolated_url(engine.url)
    check_pipeline_safety_gates(settings)
    now = clock().astimezone(ISTANBUL)
    if (type(day) is not date or not date(2026, 7, 1) <= day < date(2027, 7, 1)
            or not 0 <= (now.date() - day).days <= 3):
        raise ValueError("INVALID_DAILY_RETRY_WINDOW")
    if type(output) is not InMemoryObjectStore or (isinstance(source, R2ObjectStore) and source.bucket != BUCKET):
        raise PermissionError("INVALID_ARCHIVE_SCOPE")
    report = {"day": day.isoformat(), "r2_put": "NOT_RUN", "deletion": "NOT_RUN",
              "field_coverage": dict.fromkeys(STATS_FIELDS, "NOT_PROVIDED"),
              "analysis_ready": False, "model_status": "MODEL_NOT_CALIBRATED"}
    with daily_lock(engine, day) as held, Session(engine) as session:
        if not held:
            return {**report, "status": "ALREADY_RUNNING"}
        report["ingest"] = run_bundesliga_ingest_pipeline(
            day, dry_run=False, settings=settings, session=session, provider=provider,
            stage_observations=True, clock=clock,
        )
        if report["ingest"]["status"] != "COMPLETED":
            return {**report, "status": report["ingest"]["status"]}
        start, end = _day_bounds(day)
        rows = session.execute(select(ActiveMatch, MatchResult)
            .outerjoin(MatchResult, MatchResult.match_id == ActiveMatch.id)
            .where(ActiveMatch.provider == "openligadb", ActiveMatch.league_id == LEAGUE, ActiveMatch.season == SEASON,
                   ActiveMatch.start_time >= start, ActiveMatch.start_time < end)
            .order_by(ActiveMatch.start_time, ActiveMatch.id).limit(MAX_MATCHES + 1)).all()
        if len(rows) > MAX_MATCHES:
            return {**report, "status": "MATCH_LIMIT_EXCEEDED"}
        report["finals"] = []
        if any(match.status == "FINISHED" for match, _ in rows):
            try:
                independent = read_day(analysis.ArchiveReads(source, 30), LEAGUE, SEASON, day, with_receipt=True)
            except Exception:
                return {**report, "status": "INDEPENDENT_SOURCE_UNAVAILABLE"}
            report["finals"] = reconcile(session, rows, independent, day, clock())
            session.commit()
        report["prematch"] = "NOT_RUN"
        if any(match.status == "SCHEDULED" and match.start_time > clock() for match, _ in rows):
            future = {ordered_pair({"home_team": m.home_team, "away_team": m.away_team}): m.start_time for m, _ in rows
                      if m.status == "SCHEDULED" and m.start_time > clock()}
            report["prematch"] = analysis.run(day, source, max_reads=MAX_SOURCE_READS - 30,
                leagues={LEAGUE}, fixture_filter=lambda row: future.get(ordered_pair(row), start) > clock())
        plan = plan_verified_finals(session, day)
        for row in plan["rows"]:
            for metric in json.loads(row["technical"]):
                report["field_coverage"][TECHNICAL_FIELDS[metric]] = "AVAILABLE"
        report["archive"] = {k: v for k, v in plan.items() if k != "rows"}
        if any(item["status"] == "FINAL_SCORE_CONFLICT" for item in report["finals"]):
            return {**report, "status": "FINAL_SCORE_CONFLICT"}
        if plan["status"] != "READY":
            return {**report, "status": "PENDING"}
        try:
            report["archive"] = rehearse_verified_archive(
                session, day, approval_sha256=plan["plan_sha256"], store=output)
        except (ValueError, RuntimeError, OSError):
            return {**report, "status": "ARCHIVE_READBACK_FAILED"}
        report["analysis_ready"] = report["archive"]["archive_status"] == "VERIFIED_IN_MEMORY"
        return {**report, "status": "VERIFIED_IN_MEMORY" if report["analysis_ready"] else "PENDING"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", type=date.fromisoformat, default=datetime.now(ISTANBUL).date())
    parser.add_argument("--rehearse", action="store_true", required=True)
    args = parser.parse_args(argv)
    engine = None
    try:
        engine = create_engine(isolated_url(os.getenv("V46_TEST_DATABASE_URL", "")), pool_pre_ping=True)
        cfg = Settings(_env_file=None, bundesliga_ingest_enabled=True, **{
            key: os.getenv(f"DAILY_ANALYSIS_READ_{key.upper()}") or None
            for key in ("r2_endpoint", "r2_bucket", "r2_access_key_id", "r2_secret_access_key")
        })
        if not cfg.r2_configured:
            raise PermissionError("INDEPENDENT_READ_ARCHIVE_REQUIRED")
        from botocore.config import Config
        source = R2ObjectStore(settings=cfg, client_config=Config(
            connect_timeout=2, read_timeout=4, retries={"total_max_attempts": 1}))
        try:
            with OpenLigaDBProvider(max_retries=1, timeout_seconds=6) as provider:
                report = run(args.day, engine, source, settings=cfg, output=InMemoryObjectStore(), provider=provider)
        finally:
            source.client.close()
    except Exception:
        report = {"status": "BLOCKED", "r2_put": "NOT_RUN"}
    finally:
        if engine is not None:
            engine.dispose()
    print(json.dumps(report, default=str))
    return 0 if report["status"] in {"PENDING", "VERIFIED_IN_MEMORY"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
