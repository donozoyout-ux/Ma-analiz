from datetime import datetime, timedelta
from uuid import uuid4
from fastapi.testclient import TestClient
import pytest

from app.main import app
from app.api import local_archive as archive, daily_prediction, public_views as views
from app.jobs import v6610_daily


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("MA_ANALIZ_R2_READ_ONLY", "1")
    monkeypatch.setenv("MA_ANALIZ_V6610", "1")
    return TestClient(app)


@pytest.mark.parametrize("path", [
    "/api/v1/local-archive?day=2025-01-01", "/api/v1/local-archive?team=City",
    "/api/v1/local-archive?season=2024-2025", "/api/v1/local-archive?league=en.pl",
    "/api/v1/local-archive/status", "/api/v1/local-archive/leagues/en.pl",
    "/api/v1/fixtures/daily?day=2020-01-01", "/api/v1/fixtures/daily?day=a&day=b",
    "/api/v1/h2h?league=en.pl&home_team=A&away_team=B", "/api/h2h",
    "/api/v1/v6/daily/matches", "/api/v1/v6/daily/predictions?day=2024-12-13",
    "/api/v1/v6/daily/performance?days=999", "/api/v1/local-archive?offset=1",
])
def test_not_a_bulk_feed(client, path):
    assert client.get(path).status_code in (403,404)


def test_scope_and_redaction(client, monkeypatch):
    today = datetime.now(views.IST).date()
    row = dict(id=str(uuid4()), home_team="A", away_team="B", score=[0,1], date=str(today),
               home_provider_team_id=42, source_match_id="raw", source_url="upstream")
    monkeypatch.setattr(daily_prediction,"nearby_fixtures",lambda *_:dict(matches=[row]))
    monkeypatch.setattr(daily_prediction,"with_active_fixtures",lambda data,*_:data)
    url = "/api/v1/fixtures/daily?day="
    for offset in (0,6):
        body = client.get(url+str(today+timedelta(days=offset))).json()
        assert body["matches"] == [{k:row[k] for k in ("id","score","date","home_team","away_team")}]
    assert client.get(url+str(today+timedelta(days=7))).status_code == 403
    assert client.post("/api/v1/local-archive").status_code == 405


def test_archive_display_only(client,monkeypatch):
    rows = {str(uuid4()):dict(league="en.pl",season="2025-2026",date="2026-04-14",home_team="A",
                             away_team="B", regulation=[0,0],kickoff_utc="2026-04-14T10:00:00Z",
                             provider_match_id=str(i)) for i in range(61)}
    monkeypatch.setattr(archive,"_candidate",lambda:None)
    monkeypatch.setattr(archive,"archive_data",lambda:(rows,[],"pin","test"))
    data = client.get("/api/v1/local-archive").json()
    assert len(data["items"]) == 60 and data["items"][0]["regulation"] == [0,0]
    assert all("provider_match_id" not in r for r in data["items"])
    hidden, = set(rows)-{r["id"] for r in data["items"]}
    assert client.get("/api/v1/local-archive/"+hidden).status_code == 404


def test_h2h_bound_to_fixture(client,monkeypatch):
    now = datetime.now(views.IST).replace(microsecond=0)
    row = dict(id=str(uuid4()), league_id="en.pl", home_team="A", away_team="B",
               date=str(now.date()), kickoff_time=now.isoformat(), source_match_id="private",
               home_provider_team_id=51,away_provider_team_id=52)
    monkeypatch.setattr(v6610_daily,"web_state",lambda:dict(days={row["date"]:[row]}))
    from app.api import routes
    monkeypatch.delenv("MA_ANALIZ_V72_MANIFEST_SHA",raising=False)
    monkeypatch.setattr(routes,"_load_league_rows",lambda league:[])
    q = dict(home_team="A",away_team="B",match_id=row["id"],league="en.pl",as_of=now.isoformat())
    url = "/api/v1/h2h"
    assert client.get(url,params=dict(q,home_team="C")).status_code == 422
    assert client.get(url,params=dict(q,as_of=(now-timedelta(days=1)).isoformat())).status_code == 422
    result = client.get(url,params=q).json()
    assert result["team_a"] == {"name":"A"} and result["windows"]["all"]["played"] == 0


def test_daily_coverage_is_not_empty_calendar():
    result = views.display("fixtures/daily", {"matches": [
        {"league_id": "de.bl1", "id": "ok"},
        {"league_id": "en.pl", "schedule_conflict": True},
    ], "blocked_leagues": [{"league_id": "tr.1", "reason": "private"}],
        "failures": [{"league_id": "es.1", "reason": "private"}]})
    states = {r["league_id"]: r for r in result["league_coverage"]}
    assert states["tr.1"]["status"] == "SOURCE_BLOCKED"
    assert states["es.1"]["status"] == "SOURCE_UNAVAILABLE"
    assert states["en.pl"]["status"] == "SCHEDULE_CONFLICT"
    assert states["fr.1"]["status"] == "UNCONFIRMED"
    assert states["de.bl1"]["matches"] == 1
    assert all(r["calendar_complete"] is False for r in states.values())
    assert "private" not in str(result)
