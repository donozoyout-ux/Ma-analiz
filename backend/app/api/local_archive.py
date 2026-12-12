"""Read-only local R2 archive endpoints for the V6.4 frontend.

No PostgreSQL, no production writes. All responses are R2 source-reported
data only — never fabricated scores, fixtures, or predictions.
"""
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query

from app.api.r2_daily_bulletin import DOMESTIC_LEAGUES, build_daily, build_upcoming
from app.storage.r2 import R2ObjectStore, R2NotConfigured

router = APIRouter(tags=["Local R2 archive"])
ISTANBUL = ZoneInfo("Europe/Istanbul")


def _open_store() -> R2ObjectStore:
    try:
        store = R2ObjectStore()
        if store.bucket != "sports-analytics":
            store.client.close()
            raise ValueError("R2_BUCKET_MISMATCH")
        return store
    except R2NotConfigured:
        raise HTTPException(status_code=503, detail="R2_NOT_CONFIGURED")
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/local-archive/status")
def local_archive_status() -> dict[str, Any]:
    """Read-only archive readiness. Never touches PostgreSQL."""
    try:
        store = _open_store()
    except HTTPException:
        return {
            "status": "R2_NOT_CONFIGURED",
            "storage_mode": "R2_ONLY",
            "postgres_connections": 0,
            "r2_reads": 0,
            "r2_writes": 0,
            "r2_deletes": 0,
            "available_leagues": [],
            "seasons": ["2024-2025", "2025-2026", "2026-2027"],
            "message": "R2 credentials not configured; local read path unavailable.",
        }
    try:
        return {
            "status": "R2_READ_ONLY",
            "storage_mode": "R2_ONLY",
            "postgres_connections": 0,
            "r2_reads": 0,
            "r2_writes": 0,
            "r2_deletes": 0,
            "available_leagues": sorted(DOMESTIC_LEAGUES.keys()),
            "seasons": ["2024-2025", "2025-2026", "2026-2027"],
            "message": "R2 read-only archive; production write disabled.",
        }
    finally:
        close = getattr(getattr(store, "client", None), "close", None)
        if callable(close):
            close()


@router.get("/local-archive/{league_id}")
def local_archive_league(
    league_id: str,
    day: date = Query(default_factory=datetime.now(ISTANBUL).date),
) -> dict[str, Any]:
    """Read-only fixtures for one league/day from R2 archive. No SQL."""
    if league_id not in DOMESTIC_LEAGUES:
        raise HTTPException(status_code=422, detail="LEAGUE_NOT_SUPPORTED")
    try:
        result = build_daily(day)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception:
        raise HTTPException(status_code=503, detail="R2_ARCHIVE_UNAVAILABLE")
    league_matches = [row for row in result["matches"] if row["league_id"] == league_id]
    return {
        "league_id": league_id,
        "league_name": DOMESTIC_LEAGUES[league_id],
        "day": day.isoformat(),
        "matches": league_matches,
        "count": len(league_matches),
        "source": "R2 / OpenFootball",
        "read_only": True,
    }
