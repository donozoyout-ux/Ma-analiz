"""Read-only R2 daily bulletin contract."""
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException
from app.api import r2_daily_bulletin as bulletin


class FakeStore:
    bucket = bulletin.BUCKET
    def __init__(self):
        self.client = SimpleNamespace(close=lambda: None)


def test_daily_fixture_scope_and_scoreless_without_fake_kickoff(monkeypatch):
    today = datetime.now(ZoneInfo("Europe/Istanbul")).date()
    if bulletin._season(today) != "2026-2027":
        pytest.skip("Daily bulletin currently supports 2026–27 only")
    calls = []
    def reader(store, league, season, day):
        calls.append(league)
        return [{"id": league + ":fixture", "home_team": "A", "away_team": "B",
                 "date": day.isoformat(), "regulation": None, "verification": "SOURCE_REPORTED"}]
    monkeypatch.setattr(bulletin, "read_day", reader)
    result = bulletin.build_daily(today, store_factory=FakeStore)
    assert calls == list(bulletin.LEAGUES)
    assert len(result["matches"]) == 6
    assert all(row["score"] is None and row["kickoff_time"] is None
               and row["status"] == "FIXTURE_ONLY" for row in result["matches"])
    assert result["blocked_leagues"][0]["league_id"] == "tr.1"
    assert not result["live_guaranteed"]


def test_daily_partial_source_failures_are_visible(monkeypatch):
    today = datetime.now(ZoneInfo("Europe/Istanbul")).date()
    if bulletin._season(today) != "2026-2027":
        pytest.skip("Daily bulletin currently supports 2026–27 only")
    def reader(store, league, season, day):
        if league == "be.1":
            raise ValueError("corrupt")
        return []
    monkeypatch.setattr(bulletin, "read_day", reader)
    result = bulletin.build_daily(today, store_factory=FakeStore)
    assert result["failures"] == [{"league_id": "be.1", "reason": "R2_ARCHIVE_UNAVAILABLE"}]
    assert result["matches"] == []


def test_daily_rejects_unsupported_date_before_r2_access():
    today = datetime.now(ZoneInfo("Europe/Istanbul")).date()
    with pytest.raises(ValueError, match="DAY_OUT_OF_WINDOW"):
        bulletin.build_daily(today.replace(year=2023), store_factory=lambda: (_ for _ in ()).throw(AssertionError("read R2")))


def test_endpoint_fail_closed_when_every_r2_source_unavailable(monkeypatch):
    bulletin._CACHE.clear()
    today = datetime.now(ZoneInfo("Europe/Istanbul")).date()
    monkeypatch.setattr(bulletin, "build_daily", lambda day: {
        "failures": [{"league_id": code} for code in bulletin.LEAGUES], "matches": [], "available_leagues": []})
    with pytest.raises(HTTPException) as exc:
        bulletin.daily_fixtures(today)
    assert exc.value.status_code == 503


def test_turkish_historical_daily_matches_are_available(monkeypatch):
    day = datetime(2025, 5, 25).date()
    monkeypatch.setattr(bulletin, "read_day", lambda *_: [])
    monkeypatch.setattr(bulletin, "read_legacy", lambda store, league, season: [{
        "id": "synthetic", "home_team": "A", "away_team": "B", "date": day.isoformat(),
        "regulation": [1, 0], "verification": "SOURCE_REPORTED",
    }] if league == "tr.1" else [])
    result = bulletin.build_daily(day, store_factory=FakeStore)
    assert not result["blocked_leagues"]
    assert result["matches"][0]["league_id"] == "tr.1"
    assert result["matches"][0]["score"] == [1, 0]


def test_upcoming_window_finds_later_premier_league_fixture_without_kickoff(monkeypatch):
    from datetime import timedelta
    today = datetime.now(ZoneInfo("Europe/Istanbul")).date()
    calls = []
    def fake_day(store, league, season, day):
        calls.append((league, day))
        if league == "en.pl" and day == today + timedelta(days=4):
            return [{"id": "premier-future", "home_team": "A", "away_team": "B",
                     "date": day.isoformat(), "regulation": None, "verification": "SOURCE_REPORTED"}]
        return []
    monkeypatch.setattr(bulletin, "read_day", fake_day)
    result = bulletin.build_upcoming(today, league="en.pl", days=7, store_factory=FakeStore)
    assert len(calls) == 7
    assert {league for league, _ in calls} == {"en.pl"}
    assert len(result["matches"]) == 1
    assert result["matches"][0]["date"] == (today + timedelta(days=4)).isoformat()
    assert result["matches"][0]["kickoff_time"] is None
    assert result["matches"][0]["status"] == "FIXTURE_ONLY"
    assert result["matches"][0]["score"] is None


def test_upcoming_window_bounded_and_source_failures_visible(monkeypatch):
    from datetime import timedelta
    today = datetime.now(ZoneInfo("Europe/Istanbul")).date()
    with pytest.raises(ValueError, match="BROAD_WINDOW_TOO_LARGE"):
        bulletin.build_upcoming(today, days=8, store_factory=FakeStore)
    with pytest.raises(ValueError, match="DAY_OUT_OF_WINDOW"):
        bulletin.build_upcoming(today - timedelta(days=1), store_factory=FakeStore)
    with pytest.raises(ValueError, match="DAY_OUT_OF_WINDOW"):
        bulletin.build_upcoming(today + timedelta(days=5), days=14, store_factory=FakeStore)
    with pytest.raises(ValueError, match="LEAGUE_NOT_SUPPORTED"):
        bulletin.build_upcoming(today, league="not-a-league", store_factory=FakeStore)
    def partial(store, league, season, day):
        if league == "it.1":
            raise ValueError("invalid archive")
        return []
    monkeypatch.setattr(bulletin, "read_day", partial)
    result = bulletin.build_upcoming(today, league="it.1", days=2, store_factory=FakeStore)
    assert len(result["failures"]) == 2
    assert result["matches"] == []


def test_upcoming_turkish_license_block_does_not_call_r2(monkeypatch):
    today = datetime.now(ZoneInfo("Europe/Istanbul")).date()
    monkeypatch.setattr(bulletin, "read_day", lambda *_: (_ for _ in ()).throw(AssertionError("must not read blocked data")))
    result = bulletin.build_upcoming(today, league="tr.1", days=7, store_factory=FakeStore)
    assert result["matches"] == []
    assert result["blocked_leagues"][0]["league_id"] == "tr.1"


def test_status_overview_distinguishes_zero_without_data_and_errors(monkeypatch):
    today = datetime.now(ZoneInfo("Europe/Istanbul")).date()
    def reader(_, league, __, day):
        if league == "it.1":
            raise ValueError("corrupted")
        if league in {"de.bl1", "en.pl"} and day == today:
            return [{"id": league, "home_team": "A", "away_team": "B", "date": day.isoformat(),
                     "regulation": [1, 0] if league == "de.bl1" else None, "verification": "SOURCE_REPORTED"}]
        return []
    monkeypatch.setattr(bulletin, "read_day", reader)
    result = bulletin.build_upcoming(today, days=14, overview=True, store_factory=FakeStore)
    items = {row["league_id"]: (row["status"], row["fixtures"]) for row in result["coverage"]}
    assert items["de.bl1"] == ("DOĞRULANDI", 0)
    assert items["en.pl"] == ("DOĞRULANDI", 1)
    assert items["es.1"] == ("VERİ_YOK", None)
    assert items["it.1"] == ("R2_OKUMA_HATASI", None)
    assert items["tr.1"] == ("KAYNAK_ENGELLİ", None)


def test_public_workflow_metadata_does_not_infer_fixture_reports(monkeypatch):
    class Response:
        def raise_for_status(self):
            pass
        def json(self):
            return {"workflow_runs": [
                {"id": 2, "head_branch": "main", "event": "schedule", "conclusion": "success",
                 "updated_at": "2026-12-01T04:26:00Z"},
                {"id": 1, "head_branch": "main", "event": "schedule", "conclusion": "failure",
                 "updated_at": "2026-11-30T04:26:00Z"},
            ]}
    monkeypatch.setattr(bulletin.httpx, "get", lambda *a, **k: Response())
    report = bulletin.workflow_status()
    assert report["last_success"]["url"].endswith("/2")
    assert report["last_error"]["url"].endswith("/1")
    assert report["verification"]["status"] == "NOT_CONFIGURED"
    assert report["verification"]["verified_fixtures"] is None
