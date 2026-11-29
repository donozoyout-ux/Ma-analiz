"""Read-only team performance from verified R2 archives.

Computes W/D/L, goals, home/away splits, form and clean-sheet metrics
from immutable R2 Parquet archives. No SQL, no odds, no fabricated data.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.jobs.team_performance_r2 import compute_team_stats, TeamPerformanceBlocked

router = APIRouter(tags=["R2 Team Performance"])


@router.get("/team-performance-r2")
def team_performance_r2(
    team: str = Query(min_length=1, max_length=150),
    league: str = Query("de.bl1",
                        pattern=r"^(de\.bl1|es\.1|en\.pl|tr\.1|fr\.1|it\.1|be\.1)$"),
    season: str = Query("2026-2027",
                        pattern=r"^(2024-2025|2025-2026|2026-2027|2027-2028)$"),
) -> dict[str, Any]:
    """Read-only team performance from verified R2 archives.

    Only matches with source FT scores (regulation != null) are included.
    Future fixtures are never counted as completed matches. Missing data
    is never fabricated. Odds data is not included.
    """
    try:
        return compute_team_stats(team, league=league, season=season)
    except TeamPerformanceBlocked as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except Exception:
        raise HTTPException(
            status_code=503, detail="R2_TEAM_PERFORMANCE_UNAVAILABLE"
        ) from None
