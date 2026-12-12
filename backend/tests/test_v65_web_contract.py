"""V6.5 web contract: no fake publication and no web mutations."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import v65_prediction as api
from app.storage.r2 import InMemoryObjectStore


def test_public_api_contract(monkeypatch):
    monkeypatch.setenv("MA_ANALIZ_STORAGE_MODE", "r2_only")
    monkeypatch.setattr(api, "STORE", InMemoryObjectStore())
    monkeypatch.setattr(api, "nearby_fixtures", lambda day, now: {
        "season": "2026-2027", "matches": [{"id": "offline", "league_id": "de.bl1"}],
        "failures": [], "blocked_leagues": []})
    app = FastAPI()
    app.include_router(api.router, prefix="/api/v1")
    client = TestClient(app)
    base = "/api/v1/v6/daily"
    fixtures = client.get(base + "/matches").json()
    assert fixtures["storage_mode"] == "R2_ONLY"
    assert fixtures["matches"][0]["fixture_publication"] == "UNPUBLISHED"
    assert fixtures["matches"][0]["league"] == "de.bl1"
    predictions = client.get(base + "/predictions").json()
    assert predictions["predictions"] == []
    assert predictions["status"] == "NO_CERTIFIED_PUBLICATIONS"
    for days in (7, 30, 90):
        report = client.get(base + "/performance", params={"days": days}).json()
        assert report["models"] == []
        assert report["status"] == "NO_CERTIFIED_PERFORMANCE"
        assert report["report"]["predictions"] == 0
    assert client.get(base + "/performance?days=8").status_code == 422
    assert client.post(base + "/predictions/offline").status_code in (404, 405)
    assert client.post(base + "/predictions/offline/settle").status_code in (404, 405)
