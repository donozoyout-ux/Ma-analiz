"""Read-only V6.6 worker status. Rehearsals run outside the web server."""
from os import getenv
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException

from app.core.config import get_settings
from app.jobs.v66_daily_worker import V66DailyWorker, leagues_supported
from app.storage.r2_persistent_store import PersistentObjectStore

router = APIRouter(tags=["V6.6 daily worker"])


@router.get("/v66/worker/status")
def v66_worker_status() -> dict[str, Any]:
    from app.storage.v6610 import enabled
    if enabled():
        from app.jobs.v6610_daily import web_state
        from app.jobs.local_scheduler import monitor
        root = getenv("MA_ANALIZ_WORKER_STATE")
        telemetry = monitor(Path(root), get_settings().bzzoiro_daily_request_limit) if root else {"scheduler_active": False}
        try:
            state = web_state()
        except Exception:
            telemetry["error"] = telemetry.get("error") or "WORKER_STATE_UNAVAILABLE"
            return dict(**telemetry, storage_mode="R2_ONLY", production_r2_write="DISABLED", publishable=False)
        if not root:
            telemetry["scheduler_active"] = None
            snapshot = state.get("worker_snapshot")
            if snapshot:
                telemetry.update(quota={k: snapshot[k] for k in ("requests", "blocked", "day")},
                                 quota_limit=snapshot["limit"])
        telemetry.update(release_time=state.get("release_time"), release_count=state.get("release_count"),
                         daily_rows=sum(map(len, state["days"].values())))
        return dict(**telemetry, storage_mode="R2_ONLY", publishable=False,
                    production_r2_write="DISABLED", promotion="NO_GO", model_adapter="EXPERIMENTAL",
                    outcome_adapter="SOURCE_REPORTED", cold_start=state["usage"],
                    last_run=state.get("last_run"), predictions=len(state["predictions"]),
                    last_usage=state.get("last_usage"), last_quota=state.get("last_quota"),
                    recent_jobs=state.get("completed", [])[-8:])
    return {"storage_mode": "R2_ONLY" if getenv("MA_ANALIZ_STORAGE_MODE") == "r2_only" else "LEGACY",
            "scheduler_active": False, "publishable": False, "promotion": "NO_GO",
            "model_adapter": "NOT_CONNECTED", "outcome_adapter": "NOT_CONNECTED",
            "production_r2_write": "DISABLED"}


@router.get("/v66/worker/persistence")
def v66_worker_persistence() -> dict[str, Any]:
    root = getenv("MA_ANALIZ_V66_STORE_ROOT")
    if get_settings().app_env == "production" or not root:
        raise HTTPException(503, "ISOLATED_STORE_NOT_CONFIGURED")
    if not (Path(root) / "v66_objects").is_dir():
        raise HTTPException(503, "ISOLATED_STORE_NOT_INITIALIZED")
    report = V66DailyWorker(PersistentObjectStore(root=root)).persistence_check()
    report.pop("root", None)
    return report


@router.get("/v66/worker/leagues")
def v66_worker_leagues() -> dict[str, Any]:
    return {**leagues_supported(), "collection_verified": False, "publishable": False}
