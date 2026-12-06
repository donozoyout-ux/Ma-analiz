"""Read-only technical windows over licensed, point-in-time match observations."""
from collections import defaultdict
from contextlib import contextmanager
from datetime import date, timedelta
from hashlib import sha256
import json
from types import SimpleNamespace
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select

from app.analysis.advanced_match_analysis import WINDOWS
from app.analysis.r2_match_analysis import ISTANBUL, available_seasons, team_key
from app.api.match_center import ALIASES, IndexedHistory, read_db, BoundedTechnicalReader
from app.models import ActiveMatch, ActiveStatistic, ArchiveJob, MatchResult
from app.providers.result_sources import utc
from app.storage import lifecycle
from app.storage.r2 import R2NotConfigured

METRICS = {"Corner Kicks": "corners_for", "Yellow Cards": "yellow_cards", "Red Cards": "red_cards"}
METRIC_NAMES = ("corners_for", "corners_against", "yellow_cards", "red_cards")
MAX_ROWS = 400
MAX_ARCHIVE_PARTS = 180


def fixture_key(day, home, away):
    return day, team_key(home), team_key(away)


def technical_seasons(league, season):
    earlier = [candidate for candidate in available_seasons(league) if candidate < season]
    return (season, *earlier[-1:])


def api_history(rows, teams, cutoff):
    """The sample includes scored fixtures with no technical coverage."""
    candidates = defaultdict(set)
    for row in rows:
        score = row.get("regulation")
        observed = utc(row.get("observed_at"))
        if (not score or len(score) != 2 or any(type(value) is not int or value < 0 for value in score)
                or not observed or observed >= cutoff or row["date"] >= cutoff.astimezone(ISTANBUL).date().isoformat()):
            continue
        key = fixture_key(row["date"], row["home_team"], row["away_team"])
        if teams.intersection(key[1:]):
            candidates[key].add(tuple(score))
    return candidates


def usable(session, match, result, stat, cutoff, snapshot_only):
    if not lifecycle.technical_valid(stat, result, cutoff, match):
        return False
    permission = lifecycle.policy_for(session, match, "statistics", stat)
    if not permission or (permission["licence"], permission["reference"]) != (stat.licence, stat.permission_reference):
        return False
    return not snapshot_only or lifecycle.policy_for(session, match, "analysis_snapshots", stat) == permission


def archive_stats(session, league, season, candidates, cutoff, *, store=None):
    """Only inspect ledger-addressed partitions near the selected fixtures.

    Uses BoundedTechnicalReader with max 4 parallel R2 reads and 15s hard timeout.
    RAM cache for SHA-256 verified immutable objects. Partial failures are logged
    and skipped rather than failing the entire analysis. All license/FINAL validation
    checks are preserved. Missing data is not treated as zero.

    Args:
        session: SQLAlchemy session (read-only)
        league: League code (e.g. "es.1")
        season: Season string (e.g. "2026-2027")
        candidates: Dict mapping fixture_key -> set of (home_score, away_score)
        cutoff: UTC datetime cutoff for valid observations
        store: R2 store object (optional; falls back to in-memory for tests)

    Returns:
        List of (key, match, result, stat, saved) tuples for valid observations
    """
    if not candidates:
        return []

    # Lifecycle partitions are UTC and fixtures are scoped in Istanbul time.
    days = set()
    fixtures = set()
    for day, home, away in candidates:
        marker = lifecycle.technical_fixture_prefix(day, home, away)
        for alias in ALIASES.get(league, (league,)):
            for utc_day in (day, date.fromisoformat(day) - timedelta(days=1)):
                prefix = f"statistics/season={season}/league={alias}/date={utc_day}/"
                days.add(prefix)
                fixtures.add(f"{prefix}part={marker}")

    legacy = and_(
        ~ArchiveJob.r2_key.contains(f"/part={lifecycle.TECHNICAL_FIXTURE_PREFIX}"),
        or_(*(ArchiveJob.r2_key.startswith(prefix) for prefix in sorted(days))),
    )

    ledgers = session.scalars(select(ArchiveJob).where(
        ArchiveJob.dataset_type == "statistics", ArchiveJob.status == "VERIFIED",
        or_(legacy, *(ArchiveJob.r2_key.startswith(prefix) for prefix in sorted(fixtures))),
    ).order_by(ArchiveJob.r2_key).limit(MAX_ARCHIVE_PARTS + 1)).all()

    if len(ledgers) > MAX_ARCHIVE_PARTS:
        raise ValueError("TECHNICAL_ARCHIVE_SCOPE_LIMIT")

    # Extract R2 keys from ledgers
    r2_keys = [ledger.r2_key for ledger in ledgers]

    # Use bounded technical reader with 4 parallel reads and 60s shared timeout budget
    reader = BoundedTechnicalReader(store=store, budget=60) if store else BoundedTechnicalReader(budget=60)
    results, errors = reader.read_parts(r2_keys)

    # Log errors structuredly
    for error in errors:
        import logging
        logging.getLogger(__name__).warning(
            "BOUNDED_TECHNICAL_READER_PARTIAL",
            extra={
                "index": error.get("index"),
                "key_prefix": error.get("key_prefix"),
                "reason": error.get("reason"),
                "reader_log": reader.log[-5:] if reader.log else []
            }
        )

    # Build observations from successful reads only
    observations = []
    successful_keys = set(results.keys())

    repository = IndexedHistory(session, store=store)
    try:
        for idx, ledger in enumerate(ledgers):
            if idx not in successful_keys:
                # Skip failed reads - don't treat as zero, just continue
                continue

            row = results[idx]
            if not row:
                continue

            kickoff, available = utc(row.get("start_time")), utc(row.get("available_at"))
            if not kickoff or not available or not kickoff < cutoff or not available < cutoff:
                continue

            key = fixture_key(kickoff.astimezone(ISTANBUL).date().isoformat(), row["home_team"], row["away_team"])
            if key not in candidates or len(candidates[key]) != 1:
                continue
            if row.get("archive_format") != "lifecycle-v1" or row.get("sql_table") != "active_statistics":
                continue

            saved = json.loads(row["sql_snapshot_json"])
            if (str(saved["id"]) != row.get("sql_identity") or str(saved["match_id"]) != str(row.get("match_id"))
                    or saved["provider_match_id"] != row.get("operational_provider_match_id")
                    or saved["provider"] != row.get("operational_provider")
                    or any(saved[field] != row.get(field) for field in ("name", "unit", "period", "licence", "permission_reference", "source_url"))
                    or any(float(saved[field]) != row.get(field) for field in ("home_value", "away_value"))
                    or utc(saved["verified_at"]) != utc(row.get("verified_at"))
                    or row.get("league_id") not in ALIASES.get(league, (league,)) or row.get("season") != season):
                continue

            match = SimpleNamespace(id=UUID(saved["match_id"]), provider=saved["provider"],
                                    provider_match_id=saved["provider_match_id"], start_time=kickoff,
                                    league_id=row["league_id"], home_team=row["home_team"], away_team=row["away_team"])

            # The result reader verifies the immutable linked result against the fixture UUID and provider.
            # Use IndexedHistory.outcome for results lookup (separate from statistics part reads).
            ih = IndexedHistory(session, store=store)
            fixture = {**row, "licence": row["licence"]}
            fixture_permission = lifecycle.policy_for(session, match, "results")
            if not fixture_permission:
                continue
            fixture["licence"] = fixture_permission["licence"]
            result = ih.outcome(fixture, uid=match.id, now=cutoff,
                                scope=(None, season, match.league_id, kickoff.date()))
            if not result or (result["home_score"], result["away_score"]) not in candidates[key]:
                continue
            verified = utc(result.get("verified_at"))
            observed, checked = utc(saved.get("observed_at")), utc(saved.get("verified_at"))
            if not (verified and observed and checked and kickoff <= verified <= observed <= checked < cutoff):
                continue
            stat = SimpleNamespace(**{**saved, "observed_at": observed, "verified_at": checked,
                                       "home_value": float(saved["home_value"]), "away_value": float(saved["away_value"])})
            observations.append((key, match, SimpleNamespace(status=result["status"], verified_at=verified), stat, saved))
    finally:
        repository.close()
    return observations


def team_metrics(session, league, season, teams, cutoff, *, archive_receipts=None, history=None, store=None):
    by_name = {team_key(team): team for team in teams}
    eligible_seasons = technical_seasons(league, season)
    histories = [row for row in history or () if (row.get("season") or season) in eligible_seasons]
    candidates = api_history(histories, set(by_name), cutoff)
    fixture_seasons = defaultdict(set)
    for row in histories:
        key = fixture_key(row["date"], row["home_team"], row["away_team"])
        if key in candidates:
            fixture_seasons[key].add(row.get("season") or season)
    seasons = {season}.union(*fixture_seasons.values())
    rows = session.execute(select(ActiveMatch, MatchResult, ActiveStatistic)
        .join(MatchResult, MatchResult.match_id == ActiveMatch.id)
        .outerjoin(ActiveStatistic, (ActiveStatistic.match_id == ActiveMatch.id)
                   & ActiveStatistic.name.in_(METRICS) & (ActiveStatistic.unit == "count")
                   & (ActiveStatistic.verified_at < cutoff))
        .where(ActiveMatch.league_id.in_(ALIASES.get(league, (league,))),
               ActiveMatch.season.in_(seasons), ActiveMatch.status == "FINISHED", ActiveMatch.start_time < cutoff,
               or_(func.lower(func.trim(ActiveMatch.home_team)).in_(by_name),
                   func.lower(func.trim(ActiveMatch.away_team)).in_(by_name)),
               MatchResult.status == "FINAL", MatchResult.verified_at >= ActiveMatch.start_time,
               MatchResult.verified_at < cutoff, MatchResult.home_score >= 0, MatchResult.away_score >= 0)
        .order_by(ActiveMatch.start_time.desc(), ActiveMatch.id)
        .limit(MAX_ROWS + 1)).all()
    if len(rows) > MAX_ROWS:
        return {team: {"status": "NOT_VERIFIED"} for team in teams}

    observations = []
    identities = defaultdict(set)
    for match, result, stat in rows:
        local = lifecycle.aware(match.start_time).astimezone(ISTANBUL)
        key = fixture_key(local.date().isoformat(), match.home_team, match.away_team)
        if not set(by_name).intersection(key[1:]):
            continue
        candidates[key].add((result.home_score, result.away_score))
        identities[key].add(lifecycle.aware(match.start_time))
        fixture_seasons[key].add(match.season)
        if stat is not None:
            observations.append((key, match, result, stat, lifecycle.sql_snapshot(stat)))

    windows = {team: [key for key in sorted(candidates, reverse=True) if team_key(team) in key[1:]][:max(WINDOWS)]
               for team in teams}
    scope = {key: candidates[key] for matches in windows.values() for key in matches
             if len(candidates[key]) == 1 and len(identities[key]) <= 1 and len(fixture_seasons[key]) == 1}
    by_season = defaultdict(dict)
    for key, scores in scope.items():
        fixture_season, = fixture_seasons[key]
        by_season[fixture_season][key] = scores
    archive_unavailable = False
    for fixture_season, fixtures in by_season.items():
        try:
            observations.extend(archive_stats(session, league, fixture_season, fixtures, cutoff, store=store))
        except (OSError, ValueError, KeyError, TypeError, BotoCoreError, ClientError, R2NotConfigured):
            archive_unavailable = True

    # Copies across adapters are one observation. Conflicting latest values are held.
    revisions = defaultdict(lambda: defaultdict(lambda: defaultdict(dict)))
    kickoffs = defaultdict(set, identities)
    for key, match, result, stat, saved in observations:
        if (key not in scope or stat.name not in METRICS or stat.unit != "count"
                or not usable(session, match, result, stat, cutoff, archive_receipts is not None)):
            continue
        kickoffs[key].add(lifecycle.aware(match.start_time))
        stamp = lifecycle.aware(stat.observed_at)
        signature = (int(stat.home_value), int(stat.away_value))
        receipt = {"provider": stat.provider, "provider_statistic_id": stat.provider_statistic_id,
                   "source_url": stat.source_url, "licence": stat.licence, "permission_reference": stat.permission_reference,
                   "verified_at": lifecycle.aware(stat.verified_at).isoformat(),
                   "sha256": sha256(lifecycle.json_bytes(saved)).hexdigest()}
        revisions[key, stat.name][stat.provider][stamp].setdefault(signature, []).append(receipt)

    chosen = defaultdict(dict)
    receipts = {}
    for (key, metric), providers in revisions.items():
        latest = [versions[max(versions)] for versions in providers.values()]
        values_seen = set().union(*latest)
        if len(values_seen) == 1 and len(kickoffs[key]) == 1:
            values, = values_seen
            chosen[key][metric] = values
            for evidence in latest:
                for item in evidence[values]:
                    receipts[item["sha256"]] = item
    if archive_receipts is not None:
        archive_receipts.extend(receipts.values())

    result = {}
    for team, matches in windows.items():
        slices = {}
        for size in WINDOWS:
            buckets = {name: defaultdict(list) for name in ("all", "home", "away")}
            for key in matches[:size]:
                home = key[1] == team_key(team)
                for metric, values in chosen[key].items():
                    own, opponent = values if home else values[::-1]
                    for bucket in (buckets["all"], buckets["home" if home else "away"]):
                        bucket[METRICS[metric]].append(own)
                        if metric == "Corner Kicks":
                            bucket["corners_against"].append(opponent)
            aggregate = {side: {name: {"average": round(sum(nums) / len(nums), 2),
                                      "total": sum(nums), "matches": len(nums)}
                                for name, nums in metrics.items()} for side, metrics in buckets.items()}
            slices[str(size)] = {"fixtures": len(matches[:size]), "metrics": aggregate["all"],
                                 "home": aggregate["home"], "away": aggregate["away"]}
        metrics = slices[str(max(WINDOWS))]["metrics"]
        result[team] = {"status": "AVAILABLE" if metrics else "NOT_AVAILABLE",
                        "metrics": metrics, "windows": slices}
    return result


def attach_team_metrics(profiles, league, season, cutoff, *, preserve_archived=False, history=None, load_history=None):
    names = [profile["team"] for profile in profiles]
    try:
        with contextmanager(read_db)() as session:
            if load_history and any(not (profile.get("technical") or {}).get("windows") for profile in profiles):
                # Old snapshots did not persist per-match coverage. Only re-read the
                # fixture history if the SQL ledger knows about verified R2 statistics.
                archived = session.scalar(select(ArchiveJob.id).where(
                    ArchiveJob.dataset_type == "statistics", ArchiveJob.status == "VERIFIED",
                    ArchiveJob.league.in_(ALIASES.get(league, (league,))),
                    or_(*(ArchiveJob.r2_key.startswith(f"statistics/season={candidate}/")
                          for candidate in technical_seasons(league, season))),
                ).limit(1))
                if archived:
                    try:
                        history = load_history()
                    except HTTPException:
                        pass
            metrics = team_metrics(session, league, season, names, cutoff, history=history)
    except HTTPException:
        metrics = {name: {"status": "NOT_VERIFIED"} for name in names}
    for profile in profiles:
        archived = profile.get("technical") if preserve_archived else None
        technical = metrics[profile["team"]]
        if archived and archived["status"] == "AVAILABLE":
            technical = {**technical, **archived}
        profile["technical"] = {**technical, "metrics": {**dict.fromkeys(METRIC_NAMES), **technical.get("metrics", {})}}
