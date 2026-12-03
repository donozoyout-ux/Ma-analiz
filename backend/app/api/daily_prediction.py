"""V3 daily comparisons, experimental probabilities and evidence-gated evaluation."""
from contextlib import contextmanager
from datetime import date, datetime, timedelta
import logging
from time import monotonic
from typing import Annotated, Literal

from botocore.config import Config
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text

from app.analysis import advanced_match_analysis as descriptive
from app.analysis import daily_prediction as model
from app.analysis.prediction_publication import LEDGER, RECORD_COLUMNS, publication_matches
from app.api.analysis_technical import attach_team_metrics
from app.api.match_center import read_db
from app.api.r2_daily_bulletin import _season, read_day
from app.analysis.r2_match_analysis import ISTANBUL, LEAGUES, cutoff_at, team_key
from app.analysis.verified_read_cache import VerifiedReadCache
from app.api.r2_match_analysis import READ_METRICS, load, measured_store
from app.core.config import get_settings
from app.jobs.daily_analysis_snapshot import DAILY_MODEL, lookup_daily_snapshot
from app.jobs.daily_analysis_worker import ArchiveReads
from app.jobs.daily_prediction_worker import SOURCE_NAMES, archive_stamp, day_prefix, read_record
from app.jobs.european_league_r2 import BUCKET, SEASONS, source_block, source_versions
from app.storage.r2 import R2ObjectStore

router = APIRouter(prefix="/analysis/v3", tags=["Daily match analysis V3"])
Team = Annotated[str, Query(min_length=1, max_length=150)]
_READY = VerifiedReadCache(ttl_seconds=30, max_entries=64)
_DAILY_FEED = VerifiedReadCache(ttl_seconds=30, max_entries=2)
feed_router = APIRouter(prefix="/predictions", tags=["Daily prediction feed"])
LOGGER = logging.getLogger("uvicorn.error")


class SnapshotMissing(Exception):
    pass


def scope(league: str, season: str):
    if league not in LEAGUES or season not in SEASONS:
        raise HTTPException(422, detail="UNSUPPORTED_ARCHIVE_SCOPE")
    if blocked := source_block(league, season):
        raise HTTPException(422, detail=blocked)
    return league, season


def validated_match(
    scope_key: Annotated[tuple[str, str], Depends(scope)],
    day: date,
    home_team: Team,
    away_team: Team,
    match_id: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
):
    league, season = scope_key
    if not date(int(season[:4]), 7, 1) <= day < date(int(season[-4:]), 7, 1):
        raise HTTPException(422, detail="MATCH_OUTSIDE_SEASON")
    home, away = team_key(home_team), team_key(away_team)
    if not home or not away or home == away:
        raise HTTPException(422, detail="INVALID_COMPARISON_SCOPE")
    return league, season, day, home, away, match_id


ValidatedMatch = Annotated[tuple, Depends(validated_match)]


def match_scope(selection: ValidatedMatch):
    league, season, day, home, away, match_id = selection
    rows = load(league, season)
    matches = [row for row in rows if row["date"] == day.isoformat()
               and (match_id is None or row["id"] == match_id)
               and team_key(row["home_team"]) == home and team_key(row["away_team"]) == away]
    if len(matches) != 1:
        raise HTTPException(404, detail="VERIFIED_FIXTURE_NOT_FOUND")
    return league, season, rows, matches[0]


MatchScope = Annotated[tuple, Depends(match_scope)]


def context(league, season, match, cutoff, *, history=()):
    observations = [row["observed_at"] for row in history if row["observed_at"] is not None]
    return {
        "league": league, "season": season,
        "match": {**{key: match[key] for key in ("id", "date", "home_team", "away_team")},
                  "kickoff_time": None, "kickoff_status": "UNKNOWN"},
        "model_version": model.VERSION, "observation_cutoff": cutoff.isoformat(),
        "source_evidence": {
            "archive": "VERIFIED_R2_SOURCE_REPORTED",
            "fixture_source_url": match.get("source_url"),
            "fixture_observed_at": match["observed_at"].isoformat() if match["observed_at"] else None,
            "latest_input_observation": max(observations).isoformat() if observations else None,
            "input_source_urls": sorted({row["source_url"] for row in history if row.get("source_url")}),
        },
    }


def ready_analysis(selection, metrics):
    def read():
        metrics["snapshot_cache"] = "MISS"
        store = R2ObjectStore(client_config=Config(
            connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 1}))
        try:
            if store.bucket != BUCKET:
                raise ValueError("ARCHIVE_BUCKET_MISMATCH")
            report = lookup_daily_snapshot(measured_store(store), *selection)
            if report is None:
                raise SnapshotMissing
            return report
        finally:
            store.client.close()

    try:
        if get_settings().app_env.strip().lower() == "production":
            metrics["snapshot_cache"] = "HIT"
            return _READY.get((BUCKET, *selection), read)
        return read()
    except SnapshotMissing:
        return None
    except Exception:
        metrics["snapshot_cache"] = "UNAVAILABLE"
        return None


@router.get("/daily-match")
def daily_match(selection: ValidatedMatch, include_technical: bool = False):
    league, season, day, _, _, _ = selection
    now = datetime.now(ISTANBUL)
    started = monotonic()
    metrics = {"snapshot_cache": "SKIPPED", "season_cache": "SKIPPED", "r2_reads": 0,
               "delivery": "UNAVAILABLE", "compute_ms": 0.0}
    token = READ_METRICS.set(metrics)
    try:
        report = ready_analysis(selection, metrics) if day <= now.date() else None
        if report is None:
            _, _, rows, match = match_scope(selection)
            cutoff = min(now, cutoff_at(day))
            history = [row for row in rows if row["date"] < day.isoformat()]
            used = model.known_before(history, match, cutoff, require_evidence=True)
            compute_started = monotonic()
            calculated = descriptive.compare(history, match["home_team"], match["away_team"], cutoff, True, 10)
            metrics["compute_ms"] = round((monotonic() - compute_started) * 1000, 2)
            report = {**context(league, season, match, cutoff, history=used), **calculated,
                      "model_version": DAILY_MODEL, "analysis_delivery": "COMPUTED",
                      "generated_at": datetime.now(ISTANBUL).isoformat(),
                      "cutoff": cutoff.isoformat(), "mode": "historical", "sample_size": len(used),
                      "limitations": ["KICKOFF_UNKNOWN", "SOURCE_REPORTED_SCORES", "SELECTED_SEASON_ONLY"]}
            urls = set(report["source_evidence"]["input_source_urls"])
            pins = source_versions(league, season)
            report["source_evidence"]["input_revisions"] = sorted({pin.revision for pin in pins if pin.url in urls})
            report["source_evidence"]["fixture_revision"] = next(
                (pin.revision for pin in pins if pin.url == match.get("source_url")), None)
        if include_technical:
            if report["analysis_delivery"] == "SNAPSHOT":
                attach_team_metrics(report["teams"], league, season, min(now, cutoff_at(day)), preserve_archived=True)
            else:
                attach_team_metrics(report["teams"], league, season, min(now, cutoff_at(day)))
        metrics["delivery"] = report["analysis_delivery"]
        return report
    finally:
        READ_METRICS.reset(token)
        LOGGER.info("daily_analysis snapshot_cache=%s season_cache=%s r2_reads=%d delivery=%s compute_ms=%.2f duration_ms=%.2f",
                    metrics["snapshot_cache"], metrics["season_cache"], metrics["r2_reads"], metrics["delivery"],
                    metrics["compute_ms"], (monotonic() - started) * 1000)


@router.get("/probabilities")
def probabilities(selected: MatchScope, mode: Literal["current", "historical"] = "current"):
    league, season, rows, match = selected
    now = datetime.now(ISTANBUL)
    day = date.fromisoformat(match["date"])
    cutoff = min(now, cutoff_at(day))
    report = {**context(league, season, match, cutoff), "model_parameters": model.PARAMETERS,
              "mode": mode, "publication_status": "UNPUBLISHED", "probability_unit": "PERCENT",
              "sample_size": None, "limitations": ["KICKOFF_UNKNOWN", "SELECTED_SEASON_ONLY"]}
    # Date-only records cannot prove kickoff. A future-date preview is explicitly unpublished.
    if mode == "historical" or day <= now.date() or match["regulation"] is not None:
        return {**report, "status": "INSUFFICIENT_TEMPORAL_EVIDENCE"}
    history = model.known_before(rows, match, cutoff, require_evidence=True)
    stats = model.statistical_only(history, match, cutoff)
    report.update(context(league, season, match, cutoff, history=history),
                  sample_size=stats["coverage"], analysis_mode=stats["mode"])
    if stats["status"] == "INSUFFICIENT_DATA":
        relaxed, relaxed_means = model.fit(model.known_before(rows, match, cutoff, require_evidence=False), match)
        return {**report, "status": "INSUFFICIENT_TEMPORAL_EVIDENCE" if relaxed_means else "INSUFFICIENT_DATA",
                "candidate_sample_size": relaxed}
    result = {**report, "status": stats["status"]}
    if stats["probabilities"]:
        result["probabilities"] = model.percent_markets(stats["probabilities"])
    return result


def publication_rows(day):
    try:
        with contextmanager(read_db)() as session:
            if not session.scalar(text(f"SELECT to_regclass('public.{LEDGER}') IS NOT NULL")):
                return {}
            rows = session.execute(text(f"""
                SELECT {RECORD_COLUMNS}, CASE WHEN current_setting('track_commit_timestamp') = 'on'
                    THEN pg_xact_commit_timestamp(xmin) END AS committed_at FROM public.{LEDGER}
                WHERE publication_status = 'PUBLISHED'
                  AND kickoff >= :start AND kickoff < :finish LIMIT 101
            """), {"start": cutoff_at(day), "finish": cutoff_at(day + timedelta(days=1))}).mappings().all()
            if len(rows) > 100:
                raise ValueError("PUBLICATION_READ_LIMIT")
            return {row["publication_receipt"]: row for row in rows}
    except Exception:
        LOGGER.info("daily_prediction_publication_ledger_unavailable")
        return {}


def card(record, *, publication=None):
    forecasts = record["forecast"]
    markets = {market: {"selection": max(values, key=values.get),
                        "probability": max(values.values())}
               for market, values in forecasts["probabilities"].items()}
    return {**{name: record[name] for name in ("match_id", "day", "league", "season", "home_team", "away_team",
                                               "kickoff", "model_version", "created_at")},
            "league_name": SOURCE_NAMES[record["league"]], "status": forecasts["status"],
            "risk": "LIMITED_DATA" if forecasts["status"] != "CALIBRATED" else "MODEL_UNCERTAINTY",
            "coverage": forecasts["coverage"], "markets": markets,
            "ai": record["ai"], "source_revision": record["source"]["revision"],
            "publication_status": "PUBLISHED" if publication else "UNPUBLISHED",
            "published_at": publication["published_at"] if publication else None,
            "publication_receipt": publication["publication_receipt"] if publication else None}


def build_feed(store, day, now, receipts, *, ai_configured):
    reads = ArchiveReads(store, limit=330)
    status = "NO_ELIGIBLE_FIXTURES"
    responses, failed = [], 0
    fixture_count = 0
    season = _season(day)
    if season not in SEASONS:
        return {"day": day.isoformat(), "status": "SOURCE_UNAVAILABLE", "ai_configured": ai_configured,
                "published": [], "statistical": [], "metrics": {"r2_requests": 0}}
    published_by_key = {receipt["source_evidence"].get("prediction_key"): receipt
                        for receipt in receipts.values() if isinstance(receipt.get("source_evidence"), dict)}
    for item in reads.list_objects_bounded(day_prefix(day), 100):
        try:
            row, checksum = read_record(reads, item.key)
            if (row["day"] != day.isoformat() or row["league"] not in LEAGUES
                    or row["season"] != season or source_block(row["league"], season)
                    or archive_stamp(row["created_at"]) > now):
                raise ValueError("DAILY_PREDICTION_SCOPE_INVALID")
            receipt = published_by_key.get(item.key)
            published = receipt if receipt and publication_matches(
                receipt, item.key, checksum, row, now, archived_at=item.last_modified, require_commit=True,
            ) else None
            responses.append(card(row, publication=published))
        except (ValueError, RuntimeError, TypeError, KeyError, AttributeError):
            failed += 1
    if responses:
        status = "AVAILABLE"
    else:
        for league in LEAGUES:
            if source_block(league, season):
                continue
            try:
                fixtures = read_day(reads, league, season, day)
                fixture_count += sum(fixture["regulation"] is None for fixture in fixtures)
            except Exception:
                failed += 1
        status = ("SOURCE_UNAVAILABLE" if failed else
                  "AWAITING_ANALYSIS" if fixture_count else "NO_ELIGIBLE_FIXTURES")
    ordered = sorted(responses, key=lambda row: (row["created_at"], row["match_id"]), reverse=True)
    published = {}
    statistical = {}
    for row in ordered:
        (published if row["publication_status"] == "PUBLISHED" else statistical).setdefault(row["match_id"], row)
    return {"day": day.isoformat(), "status": status, "ai_configured": ai_configured,
            "published": list(published.values())[:12],
            "statistical": [row for key, row in statistical.items() if key not in published][:12],
            "metrics": {"r2_requests": reads.calls.total(), "unavailable": failed, "fixtures_pending": fixture_count}}


@feed_router.get("/daily")
def daily_feed():
    now = datetime.now(ISTANBUL)
    hits = 1

    def read():
        nonlocal hits
        hits = 0
        store = R2ObjectStore(client_config=Config(connect_timeout=2, read_timeout=3,
                                                  retries={"total_max_attempts": 1}))
        try:
            if store.bucket != BUCKET:
                raise ValueError("ARCHIVE_BUCKET_MISMATCH")
            return build_feed(store, now.date(), now, publication_rows(now.date()),
                              ai_configured=get_settings().groq_configured)
        finally:
            store.client.close()

    try:
        report = _DAILY_FEED.get((BUCKET, "daily-predictions", now.date().isoformat()), read)
    except Exception:
        report = {"day": now.date().isoformat(), "status": "SOURCE_UNAVAILABLE",
                  "published": [], "statistical": [], "ai_configured": get_settings().groq_configured,
                  "metrics": {"r2_requests": 0}}
    report["metrics"] = {**report["metrics"], "cached_records": hits * (len(report["published"]) + len(report["statistical"])),
                         "r2_requests": 0 if hits else report["metrics"]["r2_requests"]}
    LOGGER.info("daily_prediction_feed status=%s published=%d statistical=%d cache=%s r2_requests=%d",
                report["status"], len(report["published"]), len(report["statistical"]), bool(hits),
                report["metrics"]["r2_requests"])
    return report


@router.get("/model-evaluation")
def model_evaluation(scope_key: Annotated[tuple[str, str], Depends(scope)]):
    league, season = scope_key
    rows = load(league, season)
    now = datetime.now(ISTANBUL)
    targets = [row for row in rows if row["date"] < now.date().isoformat() and row["regulation"] is not None]
    # Production has no certified V3 publication ledger. Legacy paper predictions are a different model.
    result = model.evaluate(rows, targets=[row["id"] for row in targets], publications=[])
    return {**result, "league": league, "season": season, "match": None,
            "model_version": model.VERSION, "observation_cutoff": now.isoformat(),
            "sample_size": len(targets), "publications": [],
            "source_evidence": {"archive": "VERIFIED_R2_SOURCE_REPORTED", "publication_ledger": "NOT_CONFIGURED"},
            "excluded": {**result["excluded"], "KICKOFF_UNKNOWN": len(targets)},
            "limitations": ["EXCLUSION_REASONS_OVERLAP", "NO_VERIFIED_PREMATCH_PUBLICATIONS", "KICKOFF_UNKNOWN"]}
