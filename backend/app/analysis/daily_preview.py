"""Bounded, read-only fallback for dates without a prepared prediction record."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Lock
from time import monotonic

from app.analysis import advanced_match_analysis as descriptive, daily_prediction as model
from app.analysis.archive_readback import (
    archive_epoch, history_seasons, read_prediction_history, source_revisions,
)
from app.analysis.r2_match_analysis import cutoff_at
from app.analysis.verified_read_cache import VerifiedReadCache
from app.api.daily_fixtures import approved_catalog
from app.jobs.daily_analysis_snapshot import canonical
from app.jobs.daily_analysis_worker import ArchiveReads
from app.jobs.daily_prediction_worker import archive_stamp
from app.jobs.european_league_r2 import BUCKET, digest

_HISTORY = VerifiedReadCache(ttl_seconds=30, max_entries=24)
_HISTORY_LOCKS = tuple(Lock() for _ in range(8))


def history_for_fixture_day(store, league, season, day, *, deadline=None, reads=None, cached=True):
    reads = ArchiveReads(store, limit=140, deadline=deadline) if reads is None else reads
    index = read_prediction_history(reads, league, season, day, cached=cached, catalog_loader=approved_catalog)
    return index, reads.calls.total()


def history_cache_key(league, season, day):
    revisions = tuple(source_revisions(league, scope) for scope in history_seasons(league, season))
    return BUCKET, league, season, day.isoformat(), model.VERSION, revisions, archive_epoch()


def cached_history_for_day(store, league, season, day, *, reads=None):
    key = history_cache_key(league, season, day)
    with _HISTORY_LOCKS[hash(key) % len(_HISTORY_LOCKS)]:
        return _HISTORY.get(key, lambda: history_for_fixture_day(store, league, season, day, reads=reads)[0])


def candidate(row, now):
    kickoff = archive_stamp(row["kickoff_time"])
    return (row["score"] is None and row["status"] in {"SCHEDULED", "FIXTURE_ONLY"}
            and (kickoff is None or kickoff > now))


def fixture_observation(row):
    try:
        return archive_stamp(row.get("source_observed_at"))
    except (TypeError, ValueError):
        return None


def statistical_preview(row, history, calibration, now, *, clock=None, coverage=None):
    day = date.fromisoformat(row["date"])
    cutoff = min(cutoff_at(day), now)
    target = {**row, "id": row["id"]}
    data = model.statistical_only(history, target, cutoff, calibration=calibration)
    analysis = descriptive.compare(history, row["home_team"], row["away_team"], cutoff, True, 10)
    used = model.known_before(history, target, cutoff, require_evidence=True)
    kickoff = archive_stamp(row["kickoff_time"])
    observed = fixture_observation(row)
    generated = now if clock is None else clock()
    allowed = bool(kickoff and observed and observed <= generated < kickoff)
    if not allowed and data["probabilities"]:
        data = {**data, "status": "KICKOFF_UNVERIFIED", "probabilities": {}}
    identity = {"model": model.VERSION, "cutoff": cutoff.isoformat(),
                "fixture": [row["source_url"], row.get("source_revision"), row.get("source_sha256"),
                            row["source_match_id"], row["date"], row["kickoff_time"],
                            observed.isoformat() if observed else None],
                "calibration": calibration,
                "training": [(r["id"], r["regulation"], r["observed_at"].isoformat()) for r in used]}
    return {
        "match_id": row["id"], "day": row["date"], "league": row["league_id"], "season": row["season"],
        "home_team": row["home_team"], "away_team": row["away_team"], "kickoff": row["kickoff_time"],
        "created_at": generated.isoformat(), "cutoff": cutoff.isoformat(), "model_version": model.VERSION, "history_coverage": coverage,
        "input_sha256": digest(canonical(identity)), "forecast": data, "statistics": analysis["teams"],
        "source": {"revision": row.get("source_revision") or "",
                   "fixture": row["source"], "historical": "R2 / OpenFootball",
                   "licence": row["licence"], "url": row["source_url"], "observed_at": observed.isoformat() if observed else None,
                   "archive_day": row["archive_day"]},
        "ai": {"status": "NOT_REQUESTED", "reason": "READ_ONLY_PREVIEW"},
        "publication_status": "UNPUBLISHED",
    }


def prepare_previews(store, fixture_report, now, *, deadline=None, cached=True, clock=None,
                     captured_only=False):
    day = date.fromisoformat(fixture_report["day"])
    season = fixture_report["season"]
    groups = {}
    for row in fixture_report["matches"]:
        if day >= now.date() and candidate(row, now):
            groups.setdefault(row["league_id"], []).append(row)
    deadline = monotonic() + 7 if deadline is None else deadline

    def process(item):
        league, candidates = item
        reads = ArchiveReads(store, limit=140, deadline=deadline)
        try:
            # Today's history is sufficient for future dates because scores observed
            # from today onward are excluded by the model's effective cutoff.
            history_day = min(day, now.date())
            index = (cached_history_for_day(store, league, season, history_day, reads=reads) if cached
                     else history_for_fixture_day(store, league, season, history_day, reads=reads, cached=False)[0])
            known = [row for row in index.rows if row["observed_at"] is not None
                     and row["observed_at"] < min(now, cutoff_at(day))]
            started = monotonic()
            calibration = model.calibrate(known) if index.complete and not captured_only else {
                "markets": {}, "evaluated": 0, "holdout_start": None,
                "status": "CAPTURED_HOLDOUT_REQUIRED" if captured_only else "BOUNDED_HISTORY",
            }
            coverage = {"seasons": index.scopes, "complete": index.complete}
            return ([statistical_preview(row, index.rows, calibration, now, clock=clock, coverage=coverage)
                     for row in candidates], [], reads.calls, league, calibration, len(known), monotonic() - started)
        except Exception:
            return [], candidates, reads.calls, league, None, None, 0

    records, pending, calibrations = [], [], {}
    readings = Counter()
    compute = 0
    with ThreadPoolExecutor(max_workers=3) as pool:
        for prepared, failed, reads, league, calibration, known, elapsed in pool.map(process, groups.items()):
            records.extend(prepared)
            pending.extend({**row, "reason": "HISTORY_UNAVAILABLE"} for row in failed)
            readings.update(reads)
            compute += elapsed
            if calibration is not None:
                calibrations[league] = {**calibration, "known_before_cutoff": known}
    skips = Counter(record["forecast"]["status"] for record in records
                    if not record["forecast"]["probabilities"])
    if pending:
        skips["HISTORY_UNAVAILABLE"] += len(pending)
    windows = {str(size): sum(all(team["windows"][str(size)]["status"] == "AVAILABLE"
                                 for team in record["statistics"]) for record in records)
               for size in (5, 10, 20)}
    return {"records": records, "pending": pending, "calibrations": calibrations, "skipped": dict(skips),
            "metrics": {"r2_history_requests": readings.total(), "r2_history_operations": dict(readings), "compute_ms": round(compute * 1000, 2), "candidate_matches": sum(map(len, groups.values())),
                        "statistical_analyses": len(records), "windows_sufficient": windows,
                        "model_fitted": sum(r["forecast"]["calibration"] is not None for r in records),
                        "calibrated_matches": sum(bool(r["forecast"]["probabilities"]) for r in records)}}
