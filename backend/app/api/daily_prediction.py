"""V3 daily comparisons, experimental probabilities and evidence-gated evaluation."""
from datetime import date, datetime
import logging
from time import monotonic
from typing import Annotated, Literal

from botocore.config import Config
from fastapi import APIRouter, Depends, HTTPException, Query

from app.analysis import advanced_match_analysis as descriptive
from app.analysis import daily_prediction as model
from app.api.analysis_technical import attach_team_metrics
from app.analysis.r2_match_analysis import ISTANBUL, LEAGUES, cutoff_at, team_key
from app.analysis.verified_read_cache import VerifiedReadCache
from app.api.r2_match_analysis import READ_METRICS, load, measured_store
from app.core.config import get_settings
from app.jobs.daily_analysis_snapshot import DAILY_MODEL, lookup_daily_snapshot
from app.jobs.european_league_r2 import BUCKET, SEASONS, source_block, source_versions
from app.storage.r2 import R2ObjectStore

router = APIRouter(prefix="/analysis/v3", tags=["Daily match analysis V3"])
Team = Annotated[str, Query(min_length=1, max_length=150)]
_READY = VerifiedReadCache(ttl_seconds=30, max_entries=64)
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
              "sample_size": None, "limitations": ["KICKOFF_UNKNOWN", "NOT_CALIBRATED", "SELECTED_SEASON_ONLY"]}
    # Date-only records cannot prove kickoff. A future-date preview is explicitly unpublished.
    if mode == "historical" or day <= now.date() or match["regulation"] is not None:
        return {**report, "status": "INSUFFICIENT_TEMPORAL_EVIDENCE"}
    history = model.known_before(rows, match, cutoff, require_evidence=True)
    coverage, means = model.fit(history, match)
    report.update(context(league, season, match, cutoff, history=history), sample_size=coverage)
    if means is None:
        relaxed, relaxed_means = model.fit(model.known_before(rows, match, cutoff, require_evidence=False), match)
        return {**report, "status": "INSUFFICIENT_TEMPORAL_EVIDENCE" if relaxed_means else "INSUFFICIENT_DATA",
                "candidate_sample_size": relaxed}
    markets = model.market_probabilities(*means)
    return {**report, "status": "EXPERIMENTAL_PREVIEW", "expected_goals": dict(zip(("home", "away"), means)),
            "probabilities": model.percent_markets(markets)}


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
