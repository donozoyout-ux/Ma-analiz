"""Pure/offline contract for user-initiated, unpublished AI preview."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, FastAPI
from fastapi.testclient import TestClient

from app.api import ai_preview
from app.jobs.daily_prediction_worker import EvidenceSelection


NOW = datetime(2026, 12, 5, 16, 0, tzinfo=timezone.utc)
SHA = "a" * 64


def card(*, kickoff=None, status="MODEL_NOT_CALIBRATED"):
    return {
        "match_id": "fixture:openligadb:83259", "input_sha256": SHA,
        "home_team": "Frankfurt", "away_team": "Werder Bremen",
        "coverage": {"league": 25, "home": 8, "away": 7},
        "delivery": "PREVIEW", "publication_status": "UNPUBLISHED",
        "fixture_observed_at": (NOW-timedelta(minutes=30)).isoformat(),
        "created_at": (NOW-timedelta(minutes=10)).isoformat(),
        "kickoff": (kickoff or NOW+timedelta(hours=4)).isoformat(),
        "status": status,
    }


def request():
    return ai_preview.CommentaryRequest(match_id="fixture:openligadb:83259", input_sha256=SHA)


class FakeGroq:
    model = "mock-groq"
    def __init__(self):
        self.called = 0
        self.closed = False
    def daily_commentary(self, facts, schema):
        self.called += 1
        evidence = facts["evidence"]
        ids = lambda section: [e["id"] for e in evidence if e["section"] == section]
        return {"summary": ["fixture"], **{section: ids(section)[:1]
            for section in ("home_advantages", "away_advantages", "goals",
                            "risks", "evidence", "warnings")}}
    def close(self):
        self.closed = True


@pytest.fixture(autouse=True)
def reset(monkeypatch):
    ai_preview._cache.clear()
    ai_preview._calls.clear()
    monkeypatch.setattr(ai_preview, "get_settings", lambda: SimpleNamespace(groq_configured=True))
    yield
    ai_preview._cache.clear()
    ai_preview._calls.clear()


def test_disabled_by_default_no_provider_call(monkeypatch):
    monkeypatch.delenv("AI_ON_DEMAND_PREVIEW_ENABLED", raising=False)
    with pytest.raises(HTTPException) as error:
        ai_preview.preview_commentary(request(), feed={"statistical": [card()]},
                                      now=NOW, provider_factory=lambda **_: (_ for _ in ()).throw(AssertionError()))
    assert error.value.status_code == 503 and error.value.detail == "AI_PREVIEW_DISABLED"


def test_on_demand_commentary_is_grounded_cached_unpublished(monkeypatch):
    monkeypatch.setenv("AI_ON_DEMAND_PREVIEW_ENABLED", "true")
    groq = FakeGroq()
    factory = lambda **_: groq
    feed = {"statistical": [card()]}
    first = ai_preview.preview_commentary(request(), feed=feed, now=NOW, provider_factory=factory)
    second = ai_preview.preview_commentary(request(), feed=feed, now=NOW, provider_factory=factory)
    assert first["status"] == second["status"] == "AVAILABLE"
    assert first["publication_status"] == "UNPUBLISHED"
    assert first["persistence"] == "NOT_RUN"
    assert first["sections"]["summary"] == [
        {"evidence_id": "fixture", "text": "Frankfurt – Werder Bremen karşılaşması için maç öncesi istatistiksel önizleme hazırlanmıştır."}]
    assert groq.called == 1 and groq.closed
    assert second["cache"] == "HIT"


@pytest.mark.parametrize("overrides", [
    {"publication_status":"PUBLISHED"}, {"delivery":"ARCHIVED"}, {"input_sha256":"b"*64},
    {"kickoff":NOW-timedelta(minutes=1)}, {"fixture_observed_at":(NOW+timedelta(minutes=1)).isoformat()},
    {"created_at":(NOW+timedelta(minutes=1)).isoformat()},
])
def test_rejects_non_prematch_or_unverified_source(monkeypatch, overrides):
    monkeypatch.setenv("AI_ON_DEMAND_PREVIEW_ENABLED", "true")
    row = card();row.update(overrides)
    with pytest.raises(HTTPException) as error:
        ai_preview.preview_commentary(request(), feed={"statistical":[row]},
                                      now=NOW, provider_factory=lambda **_: FakeGroq())
    assert error.value.detail == "VERIFIED_PREMATCH_PREVIEW_NOT_AVAILABLE"


def test_hourly_budget_enforced_before_api(monkeypatch):
    monkeypatch.setenv("AI_ON_DEMAND_PREVIEW_ENABLED", "true")
    from time import monotonic
    ai_preview._calls[:] = [monotonic()] * ai_preview._MAX_CALLS_PER_HOUR
    with pytest.raises(HTTPException) as error:
        ai_preview.preview_commentary(request(), feed={"statistical":[card()]},
                                      now=NOW, provider_factory=lambda **_: (_ for _ in ()).throw(AssertionError()))
    assert error.value.status_code == 429


def test_rejects_fabricated_or_invalid_model_coverage(monkeypatch):
    monkeypatch.setenv("AI_ON_DEMAND_PREVIEW_ENABLED", "true")
    row = card(); row["coverage"]["league"] = "999"
    with pytest.raises(HTTPException) as error:
        ai_preview.preview_commentary(request(), feed={"statistical":[row]},
                                      now=NOW, provider_factory=lambda **_: FakeGroq())
    assert error.value.detail == "AI_EVIDENCE_UNAVAILABLE"


def test_api_route_has_no_implicit_enabled_preview(monkeypatch):
    monkeypatch.delenv("AI_ON_DEMAND_PREVIEW_ENABLED", raising=False)
    app = FastAPI()
    app.include_router(ai_preview.router, prefix="/api/v1")
    with TestClient(app) as client:
        response = client.post("/api/v1/predictions/daily/ai-preview",
                               json={"match_id":"fixture:openligadb:83259","input_sha256":SHA})
    assert response.status_code == 503
    assert response.json()["detail"] == "AI_PREVIEW_DISABLED"
