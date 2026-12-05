"""Explicit opt-in, bounded Groq commentary for already visible R2 analysis previews.

Never stores, publishes, or changes football evidence. Disabled by default.
"""
from __future__ import annotations

from datetime import datetime, timezone
from threading import Lock
from time import monotonic
import os

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.analysis.ai import create_ai_provider
from app.analysis.r2_match_analysis import ISTANBUL
from app.core.config import get_settings
from app.jobs.daily_prediction_worker import archive_stamp, commentary

router = APIRouter(prefix="/predictions", tags=["Unpublished AI commentary preview"])

_LOCK = Lock()
_WINDOW_SECONDS = 3600
_CACHE_SECONDS = 600
_MAX_CALLS_PER_HOUR = 10
_calls: list[float] = []
_cache: dict[tuple[str, str, str], tuple[float, dict]] = {}


class CommentaryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    match_id: str = Field(min_length=1, max_length=180)
    input_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


def evidence_from_card(item: dict) -> list[dict]:
    """Generate only deterministic claims from known, source-backed model coverage."""
    coverage = item.get("coverage")
    if not isinstance(coverage, dict):
        raise ValueError("MISSING_MODEL_COVERAGE")
    if any(type(coverage.get(key)) is not int or not 0 <= coverage[key] <= 20000
           for key in ("league", "home", "away")):
        raise ValueError("INVALID_MODEL_COVERAGE")
    if item.get("status") not in {"INSUFFICIENT_DATA", "MODEL_NOT_CALIBRATED",
                                  "KICKOFF_UNVERIFIED", "CALIBRATED"}:
        raise ValueError("UNKNOWN_MODEL_STATUS")
    fixture = f"{item['home_team']} – {item['away_team']}"
    return [
        {"id": "fixture", "section": "evidence",
         "text": f"{fixture} karşılaşması için maç öncesi istatistiksel önizleme hazırlanmıştır."},
        {"id": "league_coverage", "section": "evidence",
         "text": f"Geçmiş lig örneklemi {coverage['league']} maçtır."},
        {"id": "home_coverage", "section": "home_advantages",
         "text": f"{item['home_team']} için iç saha örnekleminde {coverage['home']} maç bulunuyor."},
        {"id": "away_coverage", "section": "away_advantages",
         "text": f"{item['away_team']} için deplasman örnekleminde {coverage['away']} maç bulunuyor."},
        {"id": "calibration", "section": "risks", "text":
         ("Model bu maç için kalibrasyon eşiğini geçmedi; güvenilir bir bahis seçimi üretilemez."
          if item["status"] != "CALIBRATED" else
          "Kalibrasyon geçmiş veriye dayanır; kesin maç sonucu veya kazanç garantisi değildir.")},
        {"id": "publication", "section": "warnings",
         "text": "Bu AI yorumu yalnız bilgilendirme amaçlıdır; tahmin yayımlanmadı ve kalıcı olarak kaydedilmedi."},
    ]


def _eligible(item: dict, request: CommentaryRequest, now: datetime) -> bool:
    kickoff = archive_stamp(item.get("kickoff"))
    observed = archive_stamp(item.get("fixture_observed_at"))
    created = archive_stamp(item.get("created_at"))
    return bool(
        item.get("delivery") == "PREVIEW"
        and item.get("publication_status") == "UNPUBLISHED"
        and item.get("match_id") == request.match_id
        and item.get("input_sha256") == request.input_sha256
        and kickoff and observed and created
        and observed <= now and observed < kickoff
        and created <= now and created < kickoff and now < kickoff
    )


def preview_commentary(request: CommentaryRequest, *, feed: dict, now: datetime,
                       provider_factory=create_ai_provider) -> dict:
    if now.tzinfo is None:
        raise ValueError("INVALID_CURRENT_TIME")
    if os.getenv("AI_ON_DEMAND_PREVIEW_ENABLED") != "true":
        raise HTTPException(503, detail="AI_PREVIEW_DISABLED")
    if not get_settings().groq_configured:
        raise HTTPException(503, detail="AI_PROVIDER_NOT_CONFIGURED")
    matches = [item for item in feed.get("statistical", [])
               if isinstance(item, dict) and item.get("match_id") == request.match_id]
    if len(matches) != 1 or not _eligible(matches[0], request, now):
        raise HTTPException(409, detail="VERIFIED_PREMATCH_PREVIEW_NOT_AVAILABLE")
    item = matches[0]
    try:
        evidence = evidence_from_card(item)
    except (ValueError, KeyError, TypeError):
        raise HTTPException(422, detail="AI_EVIDENCE_UNAVAILABLE") from None

    key = (request.match_id, request.input_sha256, item["kickoff"])
    stamp = monotonic()
    # Keep the provider call within a single critical section: this prevents
    # concurrent public requests from bypassing the budget/cache.
    with _LOCK:
        _calls[:] = [t for t in _calls if stamp - t < _WINDOW_SECONDS]
        for cached_key, (at, _) in list(_cache.items()):
            if stamp - at >= _CACHE_SECONDS:
                del _cache[cached_key]
        if key in _cache:
            return {**_cache[key][1], "cache": "HIT"}
        if len(_calls) >= _MAX_CALLS_PER_HOUR:
            raise HTTPException(429, detail="AI_PREVIEW_HOURLY_LIMIT")
        _calls.append(stamp)
        try:
            provider = provider_factory(timeout_seconds=8)
        except (ValueError, RuntimeError):
            raise HTTPException(503, detail="AI_PROVIDER_UNAVAILABLE") from None
        if provider is None:
            raise HTTPException(503, detail="AI_PROVIDER_UNAVAILABLE")
        try:
            result = commentary(provider, evidence)
        finally:
            provider.close()
        report = {
            "status": result["status"], "reason": result.get("reason"),
            "sections": result.get("sections", {}), "match_id": request.match_id,
            "input_sha256": request.input_sha256, "publication_status": "UNPUBLISHED",
            "persistence": "NOT_RUN", "model_status": item["status"],
            "cache": "MISS",
        }
        if report["status"] == "AVAILABLE":
            _cache[key] = stamp, report
        return report


@router.post("/daily/ai-preview")
def commentary_endpoint(request: CommentaryRequest):
    # Fail before any R2/DB read when the service is not explicitly enabled.
    if os.getenv("AI_ON_DEMAND_PREVIEW_ENABLED") != "true":
        raise HTTPException(503, detail="AI_PREVIEW_DISABLED")
    if not get_settings().groq_configured:
        raise HTTPException(503, detail="AI_PROVIDER_NOT_CONFIGURED")
    from app.api.daily_prediction import daily_feed
    now = datetime.now(ISTANBUL)
    return preview_commentary(request, feed=daily_feed(), now=now)
