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

from app.analysis.european_team_analysis import analyze_european_team
from app.analysis.r2_match_analysis import ISTANBUL, LEAGUES, available_seasons
from app.api.r2_match_analysis import load as load_r2_season
from app.providers.european_cups import EUROPEAN_CUPS
from app.providers.openligadb import OpenLigaDBProvider, ATTRIBUTION

router = APIRouter(tags=["European competitions"])
_LOCK = threading.Lock()
_CACHE: dict[tuple[str, str], tuple[float, list[dict]]] = {}
_CACHE_SECONDS = 900
_LAST_SOURCE_CALL: dict[str, float] = {}
_MIN_SOURCE_INTERVAL = 60.0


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


@router.get("/competitions/europe/team-analysis")
def european_team_analysis(
    team: str = Query(..., min_length=1, max_length=150),
    scope: Literal["domestic", "european", "all"] = "all",
    last: int = 5,
):
    """Read-only team analysis across domestic leagues and European competitions."""
    if last not in (5, 10, 20):
        raise HTTPException(status_code=422, detail="UNSUPPORTED_FORM_WINDOW")
    all_rows = []
    for league in LEAGUES:
        for season in available_seasons(league):
            if season not in ("2024-2025", "2025-2026", "2026-2027"):
                continue
            try:
                all_rows.extend(load_r2_season(league, season))
            except HTTPException:
                continue
    return analyze_european_team(all_rows, team, scope=scope, cutoff=datetime.now(ISTANBUL), historical=False, last=last)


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


@router.get("/competitions/europe/team-analysis")
def european_team_analysis(
    team: str = Query(..., min_length=1, max_length=150),
    scope: Literal["domestic", "european", "all"] = "all",
    last: int = 5,
):
    """Read-only team analysis across domestic leagues and European competitions."""
    if last not in (5, 10, 20):
        raise HTTPException(status_code=422, detail="UNSUPPORTED_FORM_WINDOW")
    all_rows = []
    for league in LEAGUES:
        for season in available_seasons(league):
            if season not in ("2024-2025", "2025-2026", "2026-2027"):
                continue
            try:
                all_rows.extend(load_r2_season(league, season))
            except HTTPException:
                continue
    return analyze_european_team(all_rows, team, scope=scope, cutoff=datetime.now(ISTANBUL), historical=False, last=last)
