"""Read-only European cups discovery and single-day fixtures API.

Never writes to PostgreSQL/R2 and never infers betting odds. 
Source may be incomplete because OpenLigaDB is community maintained.
"""
from __future__ import annotations

from datetime import date, datetime
import threading
import time
from typing import Literal

from fastapi import APIRouter, HTTPException, Query

from app.analysis.archive_readback import canonical_team_alias
from app.analysis.european_team_analysis import analyze_european_team
from app.analysis.r2_match_analysis import ISTANBUL, LEAGUES, available_seasons, team_key
from app.analysis.verified_read_cache import VerifiedReadCache
from app.api.r2_match_analysis import load as load_r2_season
from app.providers.european_cups import EUROPEAN_CUPS
from app.providers.openligadb import OpenLigaDBProvider, ATTRIBUTION

router = APIRouter(tags=["European competitions"])
_LOCK = threading.Lock()
_CACHE: dict[tuple[str, str], tuple[float, list[dict]]] = {}
_CACHE_SECONDS = 900
_LAST_SOURCE_CALL: dict[str, float] = {}
_MIN_SOURCE_INTERVAL = 60.0
_EURO_SEASON_CACHE = VerifiedReadCache(ttl_seconds=60, max_entries=24)
_TEAM_LEAGUE_INDEX: dict[str, set[str]] = {}
_TEAM_ID_LEAGUE_INDEX: dict[int, set[str]] = {}
_INDEX_LOCK = threading.Lock()
_TEAM_ANALYSIS_TIMEOUT_SECONDS = 6.0
_TARGET_SEASONS_DESC = ("2026-2027", "2025-2026", "2024-2025")


@router.get("/competitions/europe")
def european_competitions():
    """Catalog only: zero external calls."""
    return {
        "season": "2026-2027",
        "provider": "openligadb",
        "odds_available": False,
        "attribution": ATTRIBUTION,
        "competitions": [{"slug": slug, **item} for slug, item in EUROPEAN_CUPS.items()],
    }


@router.get("/competitions/europe/{slug}/matches")
def european_matches(
    slug: str,
    day: date = Query(..., description="Europe/Istanbul local date YYYY-MM-DD"),
):
    entry = EUROPEAN_CUPS.get(slug)
    if entry is None:
        raise HTTPException(status_code=404, detail="COMPETITION_NOT_FOUND")
    if not date(2026, 7, 1) <= day <= date(2027, 6, 30):
        raise HTTPException(status_code=422, detail="SEASON_OUT_OF_SCOPE")
    key = (slug, day.isoformat())

    # A single lock prevents concurrent cache-miss storms on one Render worker.
    # Requests beyond quota return 429, not fabricated or stale source data.
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and time.monotonic() - cached[0] < _CACHE_SECONDS:
            matches = cached[1]
        else:
            # Each OpenLigaDB league has its own rate budget. Switching UEFA
            # competitions is not blocked by an unrelated league's request.
            if time.monotonic() - _LAST_SOURCE_CALL.get(slug, 0.0) < _MIN_SOURCE_INTERVAL:
                raise HTTPException(status_code=429, detail="SOURCE_REQUEST_THROTTLED")
            _LAST_SOURCE_CALL[slug] = time.monotonic()
            try:
                with OpenLigaDBProvider(max_retries=1) as provider:
                    matches = provider.get_competition_matches(entry["shortcut"], day)
            except Exception as exc:
                # No provider URLs, tokens or server tracebacks in public error detail.
                raise HTTPException(status_code=503, detail="OPENLIGADB_UNAVAILABLE") from exc
            if len(matches) > 150:
                raise HTTPException(status_code=503, detail="SOURCE_SCOPE_LIMIT")
            _CACHE[key] = (time.monotonic(), matches)

    return {
        "league_id": entry["league_id"],
        "league_name": entry["name"],
        "season": entry["season"],
        "date": day.isoformat(),
        "timezone": "Europe/Istanbul",
        "provider": "openligadb",
        "attribution": ATTRIBUTION,
        "odds_available": False,
        "matches": matches,
    }


@router.get("/competitions/bundesliga/matches")
def bundesliga_matches(
    day: date = Query(..., description="Europe/Istanbul local date YYYY-MM-DD"),
):
    """Read-only Bundesliga fixture endpoint, no database or R2 side effects."""
    slug = "bundesliga"
    if not date(2026, 7, 1) <= day <= date(2027, 6, 30):
        raise HTTPException(status_code=422, detail="SEASON_OUT_OF_SCOPE")
    key = (slug, day.isoformat())
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and time.monotonic() - cached[0] < _CACHE_SECONDS:
            matches = cached[1]
        else:
            if time.monotonic() - _LAST_SOURCE_CALL.get(slug, 0.0) < _MIN_SOURCE_INTERVAL:
                raise HTTPException(status_code=429, detail="SOURCE_REQUEST_THROTTLED")
            _LAST_SOURCE_CALL[slug] = time.monotonic()
            try:
                with OpenLigaDBProvider(max_retries=1) as provider:
                    matches = provider.get_matches(day)
            except Exception as exc:
                raise HTTPException(status_code=503, detail="OPENLIGADB_UNAVAILABLE") from exc
            if len(matches) > 150:
                raise HTTPException(status_code=503, detail="SOURCE_SCOPE_LIMIT")
            _CACHE[key] = (time.monotonic(), matches)
    return {
        "league_id": "de.bl1",
        "league_name": "Bundesliga",
        "season": "2026-2027",
        "date": day.isoformat(),
        "timezone": "Europe/Istanbul",
        "provider": "openligadb",
        "attribution": ATTRIBUTION,
        "odds_available": False,
        "matches": matches,
    }


def _index_rows(league: str, rows: list[dict]) -> None:
    with _INDEX_LOCK:
        for row in rows:
            for name_f, id_f in (("home_team", "home_provider_team_id"), ("away_team", "away_provider_team_id")):
                name = row.get(name_f)
                if name:
                    _TEAM_LEAGUE_INDEX.setdefault(team_key(name), set()).add(league)
                    _TEAM_LEAGUE_INDEX.setdefault(canonical_team_alias(name), set()).add(league)
                pid = row.get(id_f)
                if isinstance(pid, int) and not isinstance(pid, bool):
                    _TEAM_ID_LEAGUE_INDEX.setdefault(pid, set()).add(league)


def _cached_season_rows(league: str, season: str, deadline: float) -> list[dict]:
    def _load():
        rows = load_r2_season(league, season)
        _index_rows(league, rows)
        return rows

    return _EURO_SEASON_CACHE.get((league, season), _load, deadline=deadline)


def _indexed_leagues_for(team: str, team_id: int | None) -> list[str]:
    with _INDEX_LOCK:
        if team_id is not None and team_id in _TEAM_ID_LEAGUE_INDEX:
            return sorted(_TEAM_ID_LEAGUE_INDEX[team_id])
        exact = team_key(team)
        if exact in _TEAM_LEAGUE_INDEX:
            return sorted(_TEAM_LEAGUE_INDEX[exact])
        alias = canonical_team_alias(team)
        if alias in _TEAM_LEAGUE_INDEX:
            return sorted(_TEAM_LEAGUE_INDEX[alias])
    return []


def _count_team_scored(rows: list[dict], team: str, team_id: int | None) -> int:
    exact, alias = team_key(team), canonical_team_alias(team)
    count = 0
    for row in rows:
        if row.get("regulation") is None:
            continue
        for name_f, id_f in (("home_team", "home_provider_team_id"), ("away_team", "away_provider_team_id")):
            pid = row.get(id_f)
            name = row.get(name_f) or ""
            if (team_id is not None and pid == team_id) or team_key(name) == exact or canonical_team_alias(name) == alias:
                count += 1
                break
    return count


@router.get("/competitions/europe/team-analysis")
def european_team_analysis(
    team: str = Query(..., min_length=1, max_length=150),
    scope: Literal["domestic", "european", "all"] = "all",
    last: int = 5,
    team_id: int | None = None,
):
    """Read-only team analysis across domestic leagues and European competitions."""
    if last not in (5, 10, 20):
        raise HTTPException(status_code=422, detail="UNSUPPORTED_FORM_WINDOW")

    deadline = time.monotonic() + _TEAM_ANALYSIS_TIMEOUT_SECONDS
    target_leagues = _indexed_leagues_for(team, team_id)
    collected: list[dict] = []
    leagues_checked: set[str] = set()

    def _scan_league(league: str) -> None:
        leagues_checked.add(league)
        avail = set(available_seasons(league))
        for season in _TARGET_SEASONS_DESC:
            if season not in avail or time.monotonic() >= deadline:
                break
            try:
                collected.extend(_cached_season_rows(league, season, deadline))
            except (HTTPException, TimeoutError):
                continue
            if _count_team_scored(collected, team, team_id) >= 20:
                break

    for league in target_leagues:
        if time.monotonic() >= deadline:
            break
        _scan_league(league)

    if not target_leagues:
        for league in LEAGUES:
            if league in leagues_checked or time.monotonic() >= deadline:
                continue
            # Probe latest available season first to locate the team without scanning all 21 partitions.
            avail = [s for s in _TARGET_SEASONS_DESC if s in available_seasons(league)]
            if not avail:
                continue
            try:
                latest_rows = _cached_season_rows(league, avail[0], deadline)
            except (HTTPException, TimeoutError):
                continue
            if _count_team_scored(latest_rows, team, team_id) > 0:
                collected.extend(latest_rows)
                for season in avail[1:]:
                    if time.monotonic() >= deadline or _count_team_scored(collected, team, team_id) >= 20:
                        break
                    try:
                        collected.extend(_cached_season_rows(league, season, deadline))
                    except (HTTPException, TimeoutError):
                        continue
                break

    return analyze_european_team(
        collected,
        team,
        scope=scope,
        cutoff=datetime.now(ISTANBUL),
        historical=False,
        last=last,
        team_id=team_id,
    )
