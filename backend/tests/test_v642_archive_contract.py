"""Contract regression for the real historical profile adapter (offline only)."""
from datetime import datetime, timedelta
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import local_archive as api


def test_archive_match_has_all_windows_and_real_metrics(monkeypatch):
    now = datetime.now(api.ISTANBUL)
    target_day = now.date() - timedelta(days=2)
    uid = str(uuid4())
    rows = {}
    for index in range(22):
        row_day = target_day - timedelta(days=index + 1)
        home = index % 2 == 0
        rows[str(uuid4())] = {
            "date": row_day.isoformat(), "league": "es.1", "season": "2026-2027",
            "home_team": "Offline H" if home else "Offline A",
            "away_team": "Offline A" if home else "Offline H",
            "home_provider_team_id": 1 if home else 2, "away_provider_team_id": 2 if home else 1,
            "regulation": (2, 1) if home else (1, 2),
            "corners": (6, 3) if home else (3, 6), "first_half_corners": None,
            "yellow_cards": (2, 1) if home else (1, 2), "red_cards": (0, 0),
            "observed_at": now, "technical_observed_at": now,
            "kickoff_utc": now - timedelta(days=index + 3), "provider_match_id": str(index),
        }
    target = dict(next(iter(rows.values())), date=target_day.isoformat(), regulation=(99, 99))
    rows[uid] = target
    future = dict(target, date=(target_day + timedelta(days=1)).isoformat())
    rows[str(uuid4())] = future
    monkeypatch.setattr(api, "_load", lambda: (rows, [], "a"*64, "VERIFIED_LOCAL_PARQUET"))
    app = FastAPI()
    app.include_router(api.router, prefix="/api/v1")
    client = TestClient(app)
    base = "/api/v1/local-archive"
    listing = client.get(base, params={"league": "es.1"}).json()
    assert listing["total"] == 24 and listing["manifest"] == "a"*64
    assert all("regulation" in item and "league" in item for item in listing["items"])
    assert client.get(base + "/status").json()["verified"] is True
    result = client.get(base + "/" + uid)
    assert result.status_code == 200
    samples = result.json()["teams"][0]["samples"]
    assert set(samples) == {f"{venue}-{n}" for venue in ("all", "home", "away") for n in (5, 10, 20)}
    assert samples["all-5"]["form"]["matches"] == 5
    assert samples["all-10"]["form"]["matches"] == 10
    assert samples["all-20"]["form"]["matches"] == 20
    assert samples["home-20"]["form"]["matches"] == samples["away-20"]["form"]["matches"] == 11
    metrics = samples["all-5"]["metrics"]
    assert metrics["Korner"]["average"] == 6
    assert metrics["Kırmızı kart"]["average"] == 0
    assert metrics["İlk yarı korner"]["average"] is None
    assert metrics["Atılan gol"]["average"] == 2
    assert result.json()["analysis_kind"] == "RETROSPECTIVE_STATISTICS_NOT_PREMATCH_PUBLICATION"
    assert client.get(base + "/" + str(uuid4())).status_code == 404


def test_unconfigured_archive_is_not_success(monkeypatch):
    from fastapi import HTTPException
    def unavailable():
        raise HTTPException(503, "R2_NOT_CONFIGURED")
    monkeypatch.setattr(api, "_load", unavailable)
    app = FastAPI()
    app.include_router(api.router, prefix="/api/v1")
    client = TestClient(app)
    assert client.get("/api/v1/local-archive").status_code == 503
    assert client.get("/api/v1/local-archive/status").json()["verified"] is False
