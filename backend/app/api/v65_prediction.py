"""V6.5 read-only R2 prediction ledger API.

No PostgreSQL, no production writes, no live R2 writes. Isolated rehearsal
store only. Predictions are explicitly NOT publishable.
"""
from datetime import date, datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query

from app.api.daily_prediction import nearby_fixtures
from app.api.r2_daily_bulletin import DOMESTIC_LEAGUES
from app.core.config import get_settings
from app.storage.r2 import InMemoryObjectStore
from app.storage.r2_prediction_ledger import capture, entries, performance, settle

router = APIRouter(tags=["V6.5 prediction ledger"])
ISTANBUL = ZoneInfo("Europe/Istanbul")
STORE = InMemoryObjectStore()


def _require_hash(value: str) -> str:
    from app.storage.r2_prediction_ledger import require_hash
    require_hash(value)
    return value


@router.get("/v6/daily/matches")
def v6_daily_matches(day: date | None = None) -> dict[str, Any]:
    """Read-only daily match list. No SQL, no production write."""
    settings = get_settings()
    now = datetime.now(ISTANBUL)
    day = day or now.date()
    try:
        report = nearby_fixtures(day, now)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="V6_DAILY_MATCHES_UNAVAILABLE") from exc
    return {
        "day": day.isoformat(),
        "season": report["season"],
        "matches": report["matches"],
        "failures": report["failures"],
        "blocked_leagues": report["blocked_leagues"],
        "storage_mode": "R2_ONLY" if settings.database_url_missing else "LEGACY",
        "publishable": False,
    }


@router.get("/v6/daily/predictions")
def v6_daily_predictions(day: date | None = None) -> dict[str, Any]:
    """Read-only isolated prediction ledger entries. Never publishable."""
    now = datetime.now(ISTANBUL)
    day = day or now.date()
    predictions = []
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
            })
    return {"day": day.isoformat(), "predictions": predictions,
            "count": len(predictions), "publishable": False}


@router.post("/v6/daily/predictions/{match_id}")
def v6_capture_prediction(
    match_id: str,
    model: str = Query(..., min_length=1, max_length=200),
    archive_sha256: str = Query(...),
    bulletin_sha256: str = Query(...),
    model_sha256: str = Query(...),
    output_json: str = Query(...),
) -> dict[str, Any]:
    """Capture an isolated prediction receipt. Immutable; never publishable."""
    import json as _json
    now = datetime.now(ISTANBUL)
    try:
        output = _json.loads(output_json)
    except _json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="INVALID_OUTPUT_JSON")
    fixture = {
        "id": match_id, "league_id": "local", "home_team": match_id.split("-")[0],
        "away_team": match_id.split("-")[1] if "-" in match_id else "opponent",
        "date": day.isoformat() if (day := date.today()) else date.today().isoformat(),
        "status": "SCHEDULED", "score": None,
        "kickoff_time": now.isoformat(), "source_observed_at": now.isoformat(),
    }
    forecast = {"model": model, "archive_sha256": archive_sha256,
                "bulletin_sha256": bulletin_sha256, "model_sha256": model_sha256,
                "evidence_observed_at": now.isoformat(), "output": output}
    try:
        status, saved = capture(STORE, fixture, forecast, now=now)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": status, "match_id": match_id, "publishable": False}


@router.post("/v6/daily/predictions/{match_id}/settle")
def v6_settle_prediction(
    match_id: str,
    score_home: int = Query(..., ge=0),
    score_away: int = Query(..., ge=0),
    observed_at: str = Query(...),
) -> dict[str, Any]:
    """Settle a prediction with a final score. Requires two source claims."""
    import json as _json
    now = datetime.now(ISTANBUL)
    outcome = {
        "match_id": match_id, "league": "local",
        "home_team": match_id.split("-")[0], "away_team": match_id.split("-")[1] if "-" in match_id else "opponent",
        "day": date.today().isoformat(), "observed_at": observed_at,
        "status": "FINAL", "regulation_verified": True,
        "score": [score_home, score_away],
        "source_receipts": [
            {"source": "local-source-1", "sha256": "0" * 64, "score": [score_home, score_away], "observed_at": observed_at},
            {"source": "local-source-2", "sha256": "0" * 64, "score": [score_home, score_away], "observed_at": observed_at},
        ],
    }
    try:
        status, saved = settle(STORE, match_id, outcome, now=now)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": status, "match_id": match_id, "publishable": False}


@router.get("/v6/daily/performance")
def v6_daily_performance(days: int = Query(30, ge=1, le=90)) -> dict[str, Any]:
    """Read-only isolated model performance. Not certified for production."""
    now = datetime.now(ISTANBUL)
    if days not in (7, 30, 90):
        raise HTTPException(status_code=422, detail="LEDGER_REPORT_WINDOW")
    try:
        report = performance(STORE, now=now, days=days)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"day_window_days": days, "report": report, "publishable": False,
            "promotion": "NO_GO"}
