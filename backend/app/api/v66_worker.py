"""V6.6 isolated daily worker API. No PostgreSQL, no live R2 writes.

Endpoints expose the isolated daily worker for rehearsal only.
No scheduler activation, no production writes.
"""
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query

from app.core.config import get_settings
from app.jobs.v66_daily_worker import V66DailyWorker, leagues_supported
from app.storage.r2_persistent_store import PersistentObjectStore

router = APIRouter(tags=["V6.6 daily worker"])
ISTANBUL = ZoneInfo("Europe/Istanbul")

_STORE = PersistentObjectStore()
_WORKER = V66DailyWorker(_STORE)


@router.get("/v66/worker/run")
def v66_worker_run(day: date | None = None) -> dict[str, Any]:
    """Run the isolated daily worker for one day (rehearsal only)."""
    settings = get_settings()
    now = datetime.now(ISTANBUL)
    day = day or now.date()
    try:
        result = _WORKER.run_day(day, now=now)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503, detail="V66_WORKER_FAILED") from exc
    result["storage_mode"] = ("R2_ONLY"
                              if settings.database_url_missing else "LEGACY")
    result["publishable"] = False
    return result


@router.get("/v66/worker/status")
def v66_worker_status() -> dict[str, Any]:
    """Read-only worker status. No scheduler activation."""
    settings = get_settings()
    return {
        "storage_mode": ("R2_ONLY" if settings.database_url_missing else "LEGACY"),
        "postgres_connections": 0,
        "r2_writes": 0,
        "r2_deletes": 0,
        "scheduler_active": False,
        "publishable": False,
        "promotion": "NO_GO",
    }


@router.get("/v66/worker/persistence")
def v66_worker_persistence() -> dict[str, Any]:
    """Verify restart-safe persistence of all records."""
    return _WORKER.persistence_check()


@router.get("/v66/worker/leagues")
def v66_worker_leagues() -> dict[str, Any]:
    """Supported leagues and cups with license status."""
    return leagues_supported()
