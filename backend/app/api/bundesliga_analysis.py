"""Explicitly read-only league team performance endpoint."""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from typing import Any

from app.api.match_center import read_db
from app.jobs.bundesliga_analysis import AnalysisBlocked, get_team_stats

router = APIRouter(prefix="/league/performance", tags=["league-performance"])


@router.get("/team-performance")
def team_performance(
    team: str = Query(min_length=1, max_length=150),
    league: str = Query("de.bl1", regex="^(de\.bl1|en\.pl|es\.ll)$"),
    season: str = Query("2026-2027", regex="^(2024-2025|2025-2026|2026-2027)$"),
    session: Session = Depends(read_db),
):
    try:
        return get_team_stats(team, league=league, season=season, session=session)
    except AnalysisBlocked as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


# Legacy function for test compatibility - same signature as get_team_stats
def league_team_performance(
    team: str,
    *,
    league: str = "de.bl1",
    season: str = "2026-2027",
    session: Session | None = None,
) -> dict[str, Any]:
    """Legacy wrapper - delegates to get_team_stats and raises HTTPException."""
    try:
        return get_team_stats(team, league=league, season=season, session=session)
    except AnalysisBlocked as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


# Multi-league router for PR #69
multi_router = APIRouter(prefix="/league/performance", tags=["league-performance"])
multi_router.get("/team-performance")(team_performance)