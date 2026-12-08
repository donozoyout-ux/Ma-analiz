"""Bounded, read-only fallback for dates without a prepared prediction record."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import inspect
from time import monotonic

from app.analysis import advanced_match_analysis as descriptive, daily_prediction as model
from app.analysis.archive_readback import (
    _is_not_found_error,
    merge_with_bzzoiro,
    read_analysis_archive,
    read_legacy_history,
)
from app.archive.bzzoiro_reader import read_r2_bzzoiro_archive
from app.analysis.r2_match_analysis import cutoff_at, deduplicate, team_key
from app.analysis.verified_read_cache import VerifiedReadCache
from app.jobs.daily_analysis_snapshot import canonical
from app.jobs.daily_analysis_worker import ArchiveReads
from app.jobs.daily_prediction_worker import archive_stamp
from app.jobs.european_league_r2 import BUCKET, SEASONS, digest, source_block

_HISTORY = VerifiedReadCache(ttl_seconds=60, max_entries=24)
_LEGACY = VerifiedReadCache(ttl_seconds=60, max_entries=24)


def _teams_have_window(rows, target_teams, day, required=20):
    if not target_teams:
        return False
    day_iso = day.isoformat()
    counts = {team_key(t): 0 for t in target_teams}
    for row in rows:
        if row.get("regulation") is None or row["date"] >= day_iso:
            continue
        ht, at = team_key(row["home_team"]), team_key(row["away_team"])
        if ht in counts:
            counts[ht] += 1
        if at in counts:
            counts[at] += 1
    return all(c >= required for c in counts.values())


def history_for_fixture_day(
    store,
    league,
    season,
    day,
    *,
    deadline=None,
    reads=None,
    target_teams=None,
    return_coverage=False,
):
    reads = ArchiveReads(store, limit=420, deadline=deadline) if reads is None else reads
    index = SEASONS.index(season)
    seasons = [
        SEASONS[i] for i in range(index, -1, -1)
        if not source_block(league, SEASONS[i])
    ]
    # Read newest-to-oldest across available seasons; stop once target teams have >=20 scored matches.
    rows = []
    partial_issues = []
    for pos, scope in enumerate(seasons):
        try:
            scope_rows = (
                _LEGACY.get((BUCKET, league, scope),
                    lambda s=scope: read_legacy_history(reads, league, s), deadline=reads.deadline)
                if getattr(store, "bucket", None) == BUCKET and type(store).__name__ == "R2ObjectStore"
                else read_legacy_history(reads, league, scope)
            )
        except Exception as exc:
            if pos == 0 and not rows:
                raise
            partial_issues.append({"season": scope, "source": "openfootball", "error": type(exc).__name__})
            continue

        bzz = []
        try:
            bzz = read_r2_bzzoiro_archive(reads, league, scope).rows
        except Exception as exc:
            if not _is_not_found_error(exc):
                partial_issues.append({"season": scope, "source": "bzzoiro", "error": type(exc).__name__})

        if bzz:
            scope_rows, _ = merge_with_bzzoiro(scope_rows, bzz)
        rows.extend(scope_rows)

        if _teams_have_window(rows, target_teams, day, required=20):
            break

    if not rows:
        rows = read_analysis_archive(reads, league, season, before=day)
    result_rows = deduplicate([row for row in rows if row["date"] < day.isoformat()])
    if return_coverage:
        return result_rows, reads.calls.total(), {"partial": bool(partial_issues), "issues": partial_issues}
    return result_rows, reads.calls.total()


def _call_history(store, league, season, day, *, deadline=None, reads=None, target_teams=None):
    sig = inspect.signature(history_for_fixture_day)
    has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    kwargs = {}
    if deadline is not None and ("deadline" in sig.parameters or has_varkw):
        kwargs["deadline"] = deadline
    if reads is not None and ("reads" in sig.parameters or has_varkw):
        kwargs["reads"] = reads
    if target_teams is not None and "target_teams" in sig.parameters:
        kwargs["target_teams"] = target_teams
    if "return_coverage" in sig.parameters:
        kwargs["return_coverage"] = True
    result = history_for_fixture_day(store, league, season, day, **kwargs)
    if len(result) == 3:
        return result
    rows, count = result
    return rows, count, {"partial": False, "issues": []}


def cached_history_for_day(store, league, season, day, *, target_teams=None):
    deadline = monotonic() + 8
    team_scope = tuple(sorted({team_key(t) for t in target_teams})) if target_teams else None
    key = (BUCKET, league, season, day.isoformat(), team_scope)
    partial_holder = {}

    def _load():
        rows, _, coverage = _call_history(
            store, league, season, day, deadline=deadline, target_teams=target_teams
        )
        if coverage["partial"]:
            partial_holder["rows"] = rows
            raise RuntimeError("PARTIAL_HISTORY_NOT_CACHEABLE")
        return rows

    try:
        return _HISTORY.get(key, _load, deadline=deadline)
    except RuntimeError as exc:
        if str(exc) == "PARTIAL_HISTORY_NOT_CACHEABLE" and "rows" in partial_holder:
            return partial_holder["rows"]
        raise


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
        target_teams = tuple(sorted({t for row in candidates for t in (row["home_team"], row["away_team"])}))
        team_scope = tuple(team_key(t) for t in target_teams)
        try:
            partial_holder = {}

            def load():
                rows, _, coverage = _call_history(
                    store, league, season, day, reads=reads, target_teams=target_teams
                )
                if coverage["partial"]:
                    partial_holder["rows"] = rows
                    raise RuntimeError("PARTIAL_HISTORY_NOT_CACHEABLE")
                return rows

            if cached:
                try:
                    history = _HISTORY.get((BUCKET, league, season, day.isoformat(), team_scope), load, deadline=deadline)
                except RuntimeError as exc:
                    if str(exc) == "PARTIAL_HISTORY_NOT_CACHEABLE" and "rows" in partial_holder:
                        history = partial_holder["rows"]
                    else:
                        raise
            else:
                history = _call_history(
                    store, league, season, day, reads=reads, target_teams=target_teams
                )[0]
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
