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
