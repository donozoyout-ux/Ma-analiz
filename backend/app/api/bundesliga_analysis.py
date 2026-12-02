"""Read-only league/team performance API, with legacy Bundesliga route preserved."""
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.match_center import read_db
from app.jobs.bundesliga_analysis import AnalysisBlocked, get_team_stats

# Old browser clients call this exact URL. Never break the original route.
router = APIRouter(prefix="/bundesliga", tags=["bundesliga-analysis"])
# The general route has a different prefix, and is registered exactly once.
multi_router = APIRouter(prefix="/league/performance", tags=["league-performance"])


def league_team_performance(
    team: str,
    *,
    league: str = "de.bl1",
    season: str = "2026-2027",
    session: Session | None = None,
) -> dict[str, Any]:
    """Delegate to the verified results reader without acquiring a write session."""
    try:
        return get_team_stats(team, league=league, season=season, session=session)
    except AnalysisBlocked as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@router.get("/team-performance")
def bundesliga_team_performance(
    team: str = Query(min_length=1, max_length=150),
    session: Session = Depends(read_db),
):
    return league_team_performance(team, session=session)


@multi_router.get("/team-performance")
def team_performance(
    team: str = Query(min_length=1, max_length=150),
    league: str = Query("de.bl1", pattern=r"^(de\.bl1|en\.pl|es\.1|it\.1|fr\.1|be\.1|tr\.1)$"),
    season: str = Query("2026-2027", pattern=r"^(2024-2025|2025-2026|2026-2027)$"),
    session: Session = Depends(read_db),
):
    return league_team_performance(team, league=league, season=season, session=session)
