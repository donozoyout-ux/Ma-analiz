"""Bounded, read-only fallback for dates without a prepared prediction record."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from time import monotonic

from app.analysis import advanced_match_analysis as descriptive, daily_prediction as model
from app.analysis.archive_readback import merge_with_bzzoiro, read_analysis_archive, read_legacy_history
from app.archive.bzzoiro_reader import read_r2_bzzoiro_archive
from app.analysis.r2_match_analysis import cutoff_at, deduplicate
from app.analysis.verified_read_cache import VerifiedReadCache
from app.jobs.daily_analysis_snapshot import canonical
from app.jobs.daily_analysis_worker import ArchiveReads
from app.jobs.daily_prediction_worker import archive_stamp
from app.jobs.european_league_r2 import BUCKET, SEASONS, digest, source_block

_HISTORY = VerifiedReadCache(ttl_seconds=60, max_entries=24)
_LEGACY = VerifiedReadCache(ttl_seconds=60, max_entries=24)


def history_for_fixture_day(store, league, season, day, *, deadline=None, reads=None):
    reads = ArchiveReads(store, limit=420, deadline=deadline) if reads is None else reads
    seasons = [season]
    index = SEASONS.index(season)
    if index and not source_block(league, SEASONS[index - 1]):
        seasons.append(SEASONS[index - 1])
    # Verified bulk archives provide a complete, low-request evidence source
    # when the older daily partitions are sparse or expensive to traverse.
    rows = []
    for scope in seasons:
        try:
            rows.extend(_LEGACY.get((BUCKET, league, scope),
                lambda: read_legacy_history(reads, league, scope), deadline=reads.deadline)
                if getattr(store, "bucket", None) == BUCKET and type(store).__name__ == "R2ObjectStore"
                else read_legacy_history(reads, league, scope))
        except Exception:
            # Do not cache a history with silently missing source seasons.
            raise
    if not rows:
        rows = read_analysis_archive(reads, league, season, before=day)
    bzz_rows = []
    for scope in seasons:
        try:
            bzz_rows.extend(read_r2_bzzoiro_archive(reads, league, scope).rows)
        except Exception:
            pass
    if bzz_rows:
        rows, _ = merge_with_bzzoiro(rows, bzz_rows)
    return deduplicate([row for row in rows if row["date"] < day.isoformat()]), reads.calls.total()


def cached_history_for_day(store, league, season, day):
    deadline = monotonic() + 8
    return _HISTORY.get((BUCKET, league, season, day.isoformat()),
                        lambda: history_for_fixture_day(store, league, season, day, deadline=deadline)[0],
                        deadline=deadline)


def candidate(row, now):
    kickoff = archive_stamp(row["kickoff_time"])
    return (row["score"] is None and row["status"] in {"SCHEDULED", "FIXTURE_ONLY"}
            and (kickoff is None or kickoff > now))


def statistical_preview(row, history, calibration, now):
    day = date.fromisoformat(row["date"])
    cutoff = min(cutoff_at(day), now)
    target = {**row, "id": row["id"]}
    data = model.statistical_only(history, target, cutoff, calibration=calibration)
    analysis = descriptive.compare(history, row["home_team"], row["away_team"], cutoff, True, 10)
    used = model.known_before(history, target, cutoff, require_evidence=True)
    kickoff = archive_stamp(row["kickoff_time"])
    observed = archive_stamp(row["source_observed_at"])
    allowed = bool(kickoff and observed and observed <= now < kickoff)
    if not allowed and data["probabilities"]:
        data = {**data, "status": "KICKOFF_UNVERIFIED", "probabilities": {}}
    identity = {"model": model.VERSION, "cutoff": cutoff.isoformat(),
                "fixture": [row["source_url"], row["source_match_id"], row["date"], row["kickoff_time"]],
                "training": [(r["id"], r["regulation"], r["observed_at"].isoformat()) for r in used]}
    return {
        "match_id": row["id"], "day": row["date"], "league": row["league_id"], "season": row["season"],
        "home_team": row["home_team"], "away_team": row["away_team"], "kickoff": row["kickoff_time"],
        "created_at": now.isoformat(), "cutoff": cutoff.isoformat(), "model_version": model.VERSION,
        "input_sha256": digest(canonical(identity)), "forecast": data, "statistics": analysis["teams"],
        "source": {"revision": row.get("source_revision") or "",
                   "fixture": row["source"], "historical": "R2 / OpenFootball",
                   "licence": row["licence"], "url": row["source_url"], "observed_at": row["source_observed_at"],
                   "archive_day": row["archive_day"]},
        "ai": {"status": "NOT_REQUESTED", "reason": "READ_ONLY_PREVIEW"},
        "publication_status": "UNPUBLISHED",
    }


def prepare_previews(store, fixture_report, now, *, deadline=None, cached=True):
    day = date.fromisoformat(fixture_report["day"])
    season = fixture_report["season"]
    groups = {}
    for row in fixture_report["matches"]:
        if candidate(row, now):
            groups.setdefault(row["league_id"], []).append(row)
    deadline = monotonic() + 7 if deadline is None else deadline

    def process(item):
        league, candidates = item
        reads = ArchiveReads(store, limit=420, deadline=deadline)
        try:
            def load():
                return history_for_fixture_day(store, league, season, day, reads=reads)[0]

            history = _HISTORY.get((BUCKET, league, season, day.isoformat()), load, deadline=deadline) if cached else load()
            known = [row for row in history if row["regulation"] is not None and row["observed_at"] is not None
                     and row["observed_at"] < min(now, cutoff_at(day))]
            calibration = model.calibrate(known)
            return ([statistical_preview(row, history, calibration, now) for row in candidates],
                    [], reads.calls.total(), league, calibration, len(known))
        except Exception:
            return [], candidates, reads.calls.total(), league, None, None

    records, pending, calibrations = [], [], {}
    readings = 0
    with ThreadPoolExecutor(max_workers=3) as pool:
        for prepared, failed, reads, league, calibration, known in pool.map(process, groups.items()):
            records.extend(prepared)
            pending.extend({**row, "reason": "HISTORY_UNAVAILABLE"} for row in failed)
            readings += reads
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
            "metrics": {"r2_history_requests": readings, "candidate_matches": sum(map(len, groups.values())),
                        "statistical_analyses": len(records), "windows_sufficient": windows,
                        "model_fitted": sum(r["forecast"]["calibration"] is not None for r in records),
                        "calibrated_matches": sum(bool(r["forecast"]["probabilities"]) for r in records)}}
