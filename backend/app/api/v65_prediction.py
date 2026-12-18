"""V6.5 read-only R2 prediction ledger API.

No PostgreSQL, no production writes, no live R2 writes. Isolated rehearsal
store only. Predictions are explicitly NOT publishable.
"""
from datetime import date, datetime
from functools import lru_cache
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query

from app.api.daily_prediction import nearby_fixtures
from os import getenv
from app.storage.r2 import InMemoryObjectStore
from app.storage.r2_prediction_ledger import entries, performance
from app.storage.v6610 import enabled
from app.analysis.v6610_learning import evaluate


def experimental(now, days):
    from app.jobs.v6610_daily import web_state
    try:
        state = web_state()
        return state, evaluate(state, now, days)
    except Exception:
        raise HTTPException(503, "EXPERIMENTAL_DATA_UNAVAILABLE") from None


router = APIRouter(tags=["V6.5 prediction ledger"])
ISTANBUL = ZoneInfo("Europe/Istanbul")
STORE = InMemoryObjectStore()


@router.get("/v6/daily/matches")
def v6_daily_matches(day: date | None = None) -> dict[str, Any]:
    """Read-only daily match list. No SQL, no production write."""
    now = datetime.now(ISTANBUL)
    day = day or now.date()
    try:
        report = nearby_fixtures(day, now)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="V6_DAILY_MATCHES_UNAVAILABLE") from exc
    return {
        "day": day.isoformat(),
        "season": report["season"],
        "matches": [{**row, "league": row["league_id"],
                     "fixture_publication": "UNPUBLISHED"} for row in report["matches"]],
        "failures": report["failures"],
        "blocked_leagues": report["blocked_leagues"],
        "storage_mode": "R2_ONLY" if getenv("MA_ANALIZ_STORAGE_MODE") == "r2_only" else "LEGACY",
        "publishable": False,
    }


@router.get("/v6/daily/predictions")
def v6_daily_predictions(day: date | None = None, recent: bool = False) -> dict[str, Any]:
    """Read-only isolated prediction ledger entries. Never publishable."""
    now = datetime.now(ISTANBUL)
    day = day or now.date()
    predictions = []
    if enabled():
        state, report = experimental(now, 90)
        for mid, saved in state["predictions"].items():
            p = saved["payload"]
            if (not recent and p["day"] != day.isoformat()) or mid not in report["records"]:
                continue
            f = p["forecast"]
            predictions.append({**{k: p[k] for k in ("match_id", "day", "league", "created_at",
                                "kickoff", "home_team", "away_team")}, "model": f["model"],
                                "output": f["output"], "publishable": False, "experimental": True,
                                "data_sha256": saved["sha256"], "evaluation": report["records"][mid],
                                "decision": state.get("primary_v10", {}).get(mid)})
        predictions.sort(key=lambda p: p["created_at"], reverse=True)
        return dict(predictions=predictions, count=len(predictions), publishable=False,
                    day=day.isoformat(), status="EXPERIMENTAL", storage="R2_VERIFIED")
    for item in entries(STORE, "prediction"):
        p = item["payload"]
        if p["day"] == day.isoformat():
            predictions.append({
                "match_id": p["match_id"],
                "league": p["league"],
                "home_team": p["home_team"],
                "away_team": p["away_team"],
                "day": p["day"],
                "kickoff": p["kickoff"],
                "created_at": p["created_at"],
                "model": p["forecast"]["model"],
                "publishable": False,
                "output": None,
                "data_sha256": p["forecast"]["archive_sha256"],
                "evaluated_markets": [],
            })
    return {"day": day.isoformat(), "predictions": predictions,
            "count": len(predictions), "publishable": False,
            "status": "NO_CERTIFIED_PUBLICATIONS", "storage": "ISOLATED_VOLATILE"}


@router.get("/v6/daily/performance")
def v6_daily_performance(days: int = Query(30, ge=1, le=90)) -> dict[str, Any]:
    """Read-only isolated model performance. Not certified for production."""
    now = datetime.now(ISTANBUL)
    if days not in (7, 30, 90):
        raise HTTPException(status_code=422, detail="LEDGER_REPORT_WINDOW")
    if enabled():
        from app.analysis.v10_primary import summarize
        state, report = experimental(now, days)
        report["primary"] = summarize(state, report["records"])
        return {**report, "storage": "R2_VERIFIED", "status": "EXPERIMENTAL"}
    try:
        report = performance(STORE, now=now, days=days)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"day_window_days": days, "models": [], "report": report, "publishable": False,
            "status": "NO_CERTIFIED_PERFORMANCE", "storage": "ISOLATED_VOLATILE",
            "promotion": "NO_GO"}


@lru_cache(maxsize=1)
def _holdout():
    from app.analysis.v6610_learning import chronological
    from app.api.local_archive import archive_data
    from app.analysis.v66_archive_forecast import VERSION
    matches, _, manifest, _ = archive_data()
    return {**chronological(list(matches.values())), "model": VERSION, "archive_sha256": manifest}


@router.get("/v6/daily/backtest")
def backtest():
    if not enabled():
        raise HTTPException(503, "EXPERIMENTAL_DISABLED")
    return _holdout()
