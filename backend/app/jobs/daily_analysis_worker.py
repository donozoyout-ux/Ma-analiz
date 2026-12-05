"""Generate and verify daily analysis snapshots in memory using read-only R2 evidence."""
from argparse import ArgumentParser
from collections import Counter
from contextlib import nullcontext
from datetime import date, datetime
from pathlib import Path
from threading import Lock
from time import monotonic
import json
import os

from botocore.config import Config
from sqlalchemy import text

from app.analysis import advanced_match_analysis as engine
from app.analysis.daily_prediction import known_before
from app.analysis.r2_match_analysis import ISTANBUL, cutoff_at, deduplicate, team_key
from app.api.analysis_technical import METRIC_NAMES, team_metrics
from app.api.european_league_r2 import read_season
from app.api.r2_daily_bulletin import read_day
from app.core.config import Settings
from app.jobs.daily_analysis_snapshot import (
    DAILY_MODEL, _write_snapshot, canonical, input_archive_sha256, read_daily_snapshot, save_snapshot,
)
from app.jobs.european_league_r2 import BUCKET, LEAGUES, SEASONS, digest, source_block, source_for
from app.jobs.retention import storage_session
from app.storage.r2 import InMemoryObjectStore, R2ObjectStore

MAX_MATCHES = 100
MAX_READS = 20_000
MAX_OBJECTS = 1_000
MAX_BYTES = 128 * 1024 * 1024


class ArchiveReads:
    """Limit source operations, list pages, and total bytes. Expose only reads."""

    def __init__(self, store, limit, *, deadline=None):
        self.store = store
        self.limit = limit
        self.deadline = deadline
        self.calls = Counter()
        self.bytes = 0
        self._lock = Lock()

    def charge(self, operation):
        if self.deadline is not None and monotonic() >= self.deadline:
            raise TimeoutError("SOURCE_READ_DEADLINE")
        with self._lock:
            if self.calls.total() >= self.limit:
                raise ValueError("SOURCE_READ_BUDGET")
            self.calls[operation] += 1

    def list_objects(self, prefix):
        return self.list_objects_bounded(prefix, MAX_OBJECTS)

    def list_objects_bounded(self, prefix, limit):
        self.charge("list")
        return self.store.list_objects_bounded(prefix, min(limit, MAX_OBJECTS))

    def head_object(self, key):
        self.charge("head")
        return self.store.head_object(key)

    def get_object(self, key):
        return self.get_object_bounded(key, 4 * 1024 * 1024)

    def get_object_bounded(self, key, limit):
        self.charge("get")
        with self._lock:
            body = self.store.get_object_bounded(key, min(MAX_BYTES - self.bytes, limit))
            self.bytes += len(body)
            return body

    def get_object_with_info(self, key, limit):
        getter = getattr(self.store, "get_object_with_info", None)
        if (getter is None or (isinstance(self.store, R2ObjectStore)
                              and not getattr(self.store, "client", None))):
            info = self.head_object(key)
            if info is None:
                raise FileNotFoundError(key)
            return self.get_object_bounded(key, min(limit, info.size)), info
        self.charge("get")
        with self._lock:
            limit = min(limit, MAX_BYTES - self.bytes)
            self.bytes += limit
        payload = b""
        try:
            payload, info = getter(key, limit)
            return payload, info
        finally:
            with self._lock:
                self.bytes -= limit - len(payload)


def build_analysis_entry(fixture, day, history, technical_session=None):
    cutoff = cutoff_at(day)
    home, away = fixture["home_team"], fixture["away_team"]
    teams = {team_key(home), team_key(away)}
    relevant = [row for row in history
                if teams.intersection((team_key(row["home_team"]), team_key(row["away_team"])))]
    report = engine.compare(relevant, home, away, cutoff, True, 10)
    used = known_before(relevant, fixture, cutoff, require_evidence=True)
    latest = max((row["observed_at"] for row in used), default=None)
    technical_receipts = []
    technical = (team_metrics(technical_session, fixture["league"], fixture["season"], [home, away], cutoff,
                              archive_receipts=technical_receipts) if technical_session is not None else {})
    for team in report["teams"]:
        result = technical.get(team["team"], {"status": "NOT_AVAILABLE"})
        team["technical"] = {**result, "metrics": {**dict.fromkeys(METRIC_NAMES), **result.get("metrics", {})}}
    technical_receipts.sort(key=canonical)
    evidence = [fixture["archive_receipt"], *(row["archive_receipt"] for row in relevant)]
    receipts = {receipt["manifest_key"]: receipt for receipt in evidence}
    for receipt in receipts.values():
        if receipt["licence"] != "CC0-1.0":
            raise PermissionError("SOURCE_REUSE_NOT_APPROVED")
    entry = {
        "schema_version": 2,
        "league": fixture["league"], "season": fixture["season"], "day": day.isoformat(),
        "match_id": fixture["id"], "home_team": home, "away_team": away,
        "home_team_id": fixture["home_team_id"], "away_team_id": fixture["away_team_id"],
        "model_version": DAILY_MODEL,
        "permission_reference": fixture["archive_receipt"]["licence_url"],
        "evidence": {
            "status": "VERIFIED", "reuse_grant": "APPROVED", "observed_before_cutoff": True,
            "verified_archive_sha256": input_archive_sha256(receipts, technical_receipts),
            "technical": technical_receipts,
            "fixture": fixture["archive_receipt"],
            "history": sorted({row["archive_receipt"]["manifest_key"] for row in relevant}),
            "receipts": receipts,
        },
        "analysis": {
            "status": "ANALYZED", "report": {**report, "mode": "historical", "sample_size": len(used),
                "cutoff": cutoff.isoformat(), "latest_input_observation": latest.isoformat() if latest else None,
                "input_source_urls": sorted({row["source_url"] for row in used}), "limitations": [
                    "KICKOFF_UNKNOWN", "SOURCE_REPORTED_SCORES", "DAILY_ARCHIVE_ONLY"]},
        },
    }
    return entry


def _compute_entry(archive, fixture, day, history, technical_session):
    entry = build_analysis_entry(fixture, day, history, technical_session)
    report = entry["analysis"]["report"]
    receipt = save_snapshot(archive, entry, authorized=True)
    _, generated = read_daily_snapshot(archive, receipt["key"], receipt["sha256"])
    return {"match_id": fixture["id"], "analysis_status": report["status"], "generated_at": generated.isoformat(),
            "samples": [team["coverage"]["eligible"] for team in report["teams"]],
            **receipt}


def run(day, source, *, max_matches=MAX_MATCHES, max_reads=MAX_READS, output=None, technical_session=None):
    if not 1 <= max_matches <= MAX_MATCHES or not 1 <= max_reads <= MAX_READS:
        raise ValueError("INVALID_JOB_BOUNDS")
    if output is not None and type(output) is not InMemoryObjectStore:
        raise PermissionError("DRY_RUN_OUTPUT_MUST_BE_IN_MEMORY")
    year = day.year if day.month >= 7 else day.year - 1
    season = f"{year}-{year + 1}"
    if season not in SEASONS or day > datetime.now(ISTANBUL).date():
        raise ValueError("UNSUPPORTED_ANALYSIS_DAY")
    if isinstance(source, R2ObjectStore) and source.bucket != BUCKET:
        raise ValueError("ARCHIVE_BUCKET_MISMATCH")

    if technical_session is not None and technical_session.scalar(text("SHOW transaction_read_only")) != "on":
        raise PermissionError("TECHNICAL_SOURCE_REQUIRES_READ_ONLY_TRANSACTION")
    archive = output if output is not None else InMemoryObjectStore()
    reads = ArchiveReads(source, max_reads)
    results = []
    for league in LEAGUES:
        if blocked := source_block(league, season):
            results.append({"league": league, "status": blocked})
            continue
        records = []
        result = {"league": league, "records": records}
        results.append(result)
        try:
            fixtures = read_day(reads, league, season, day, with_receipt=True)
            result["fixtures"] = len(fixtures)
            pairs = {(team_key(row["home_team"]), team_key(row["away_team"])) for row in fixtures}
            if len(pairs) != len(fixtures):
                result["status"] = "AMBIGUOUS_FIXTURES"
                continue
            if not fixtures:
                result["status"] = "NO_VERIFIED_DAILY_FIXTURES"
                continue
            remaining = max_matches - sum(len(item.get("records", [])) for item in results)
            if remaining <= 0:
                result["status"] = "MATCH_LIMIT"
                continue
            history = deduplicate(read_season(
                reads, source_for(league, season), with_observation=True, with_receipt=True, before=day,
            ))
            for fixture in sorted(fixtures, key=lambda item: item["id"])[:remaining]:
                try:
                    records.append(_compute_entry(archive, fixture, day, history, technical_session))
                except PermissionError:
                    records.append({"match_id": fixture["id"], "status": "SOURCE_REUSE_NOT_APPROVED"})
                except Exception:
                    records.append({"match_id": fixture["id"], "status": "SNAPSHOT_VERIFICATION_FAILED"})
            result["status"] = ("MATCH_LIMIT" if remaining < len(fixtures) else
                                "PARTIAL" if any("sha256" not in row for row in records) else "CHECKED")
        except Exception:
            result["status"] = "SOURCE_READ_BUDGET" if reads.calls.total() >= max_reads else "ARCHIVE_UNAVAILABLE"

    statuses = Counter(row["status"] for row in results)
    partial = any(statuses[key] for key in ("MATCH_LIMIT", "PARTIAL", "ARCHIVE_UNAVAILABLE",
                                             "SOURCE_READ_BUDGET", "AMBIGUOUS_FIXTURES"))
    verified = [(row["key"], row["sha256"]) for item in results for row in item.get("records", [])
                if "sha256" in row]
    return {"mode": "DRY_RUN", "day": day.isoformat(), "season": season, "model_version": DAILY_MODEL,
            "publication_plan_sha256": digest(canonical(sorted(verified))) if verified and not partial else None,
            "status": "PARTIAL" if partial else "CHECKED" if verified else "NO_VERIFIED_FIXTURES",
            "reported_at": datetime.now(ISTANBUL).isoformat(),
            "snapshot_readbacks": len(verified), "source_calls": dict(reads.calls), "source_bytes": reads.bytes,
            "production_r2_put": "NOT_RUN", "leagues": results}


def publish_reviewed_day(day, source, destination, *, technical_session=None):
    """Write only an independently approved exact plan. No CLI or workflow registers this path."""
    enabled = os.getenv("DAILY_ANALYSIS_PUBLISH_ENABLED") == "true"
    approval = os.getenv("DAILY_ANALYSIS_APPROVED_PLAN_SHA256")
    if not enabled or not approval or not isinstance(destination, R2ObjectStore) or destination.bucket != BUCKET:
        raise PermissionError("DAILY_ANALYSIS_PUBLICATION_NOT_APPROVED")
    if not isinstance(source, R2ObjectStore) or source.bucket != BUCKET:
        raise PermissionError("DAILY_ANALYSIS_SOURCE_BUCKET_NOT_APPROVED")
    archive = InMemoryObjectStore()
    plan = run(day, source, output=archive, technical_session=technical_session)
    if plan["status"] != "CHECKED" or plan["publication_plan_sha256"] != approval:
        raise PermissionError("DAILY_ANALYSIS_APPROVED_PLAN_CHANGED")
    records = []
    for obj in archive.list_objects("analysis-snapshots/v2/"):
        entry, _ = read_daily_snapshot(archive, obj.key)
        receipt = _write_snapshot(destination, entry)
        read_daily_snapshot(destination, receipt["key"], receipt["sha256"])
        records.append(receipt)
    return records


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--day", type=date.fromisoformat)
    parser.add_argument("--dry-run", action="store_true", required=True)
    parser.add_argument("--max-matches", type=int, default=MAX_MATCHES)
    parser.add_argument("--max-reads", type=int, default=MAX_READS)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--read-r2", action="store_true", help="Use dedicated read-only R2 credentials.")
    args = parser.parse_args()
    day = args.day or datetime.now(ISTANBUL).date()
    report = {"mode": "DRY_RUN", "day": day.isoformat(), "status": "NOT_RUN",
              "production_r2_put": "NOT_RUN"}
    if args.read_r2:
        # Do not load the workspace .env or normal production R2 credentials.
        cfg = Settings(_env_file=None, **{
            name: os.getenv(f"DAILY_ANALYSIS_READ_{name.upper()}") or None
            for name in ("r2_endpoint", "r2_bucket", "r2_access_key_id", "r2_secret_access_key")
        })
        technical_url = os.getenv("DAILY_ANALYSIS_READ_DATABASE_URL")
        technical = Settings(_env_file=None, database_url=technical_url)
        if technical_url and not technical.database_url_valid:
            report.update(status="BLOCKED", reason="INVALID_READ_ONLY_TECHNICAL_DATABASE_URL")
        elif cfg.r2_configured:
            store = R2ObjectStore(settings=cfg, client_config=Config(
                connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 1}))
            try:
                with storage_session(technical, readonly=True) if technical_url else nullcontext() as session:
                    report = run(day, store, max_matches=args.max_matches, max_reads=args.max_reads,
                                 technical_session=session)
            except ValueError:
                report.update(status="BLOCKED", reason="INVALID_DAY_ARCHIVE_OR_LIMITS")
            except Exception:
                report.update(status="BLOCKED", reason="READ_ONLY_ANALYSIS_SOURCE_UNAVAILABLE")
            finally:
                store.client.close()
        else:
            report.update(status="BLOCKED", reason="READ_ONLY_R2_CREDENTIALS_REQUIRED")
    else:
        report["reason"] = "READ_ONLY_R2_ACCESS_NOT_REQUESTED"
    rendered = json.dumps(report, indent=2, ensure_ascii=True)
    if args.report:
        args.report.write_text(rendered + "\n", encoding="utf8")
    print(rendered)
    return int(report["status"] in {"BLOCKED", "PARTIAL"})


if __name__ == "__main__":
    raise SystemExit(main())
