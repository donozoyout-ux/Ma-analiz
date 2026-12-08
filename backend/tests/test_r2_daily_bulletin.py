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



def test_archive_coverage_distinguishes_empty_missing_failed_and_blocked():
    rows = [{"league_id": "de.bl1", "date": "2026-12-07"}]
    result = bulletin.archive_coverage(
        ["de.bl1", "en.pl", "be.1", "tr.1"], 7, rows,
        [{"league_id": "be.1", "reason": "R2_ARCHIVE_UNAVAILABLE"}],
        [{"league_id": "tr.1", "reason": "SOURCE_REUSE_NOT_APPROVED"}])
    assert [row["status"] for row in result] == [
        "PARTIAL_ARCHIVE_COVERAGE", "NO_VERIFIED_ARCHIVE_FIXTURES",
        "SOURCE_UNAVAILABLE", "SOURCE_BLOCKED"]
    assert [row["archived_matches"] for row in result] == [1, 0, None, None]
    assert not any(row["calendar_complete"] for row in result)


def test_upcoming_empty_partition_reports_unknown_calendar(monkeypatch):
    today = datetime.now(ZoneInfo("Europe/Istanbul")).date()
    monkeypatch.setattr(bulletin, "read_day", lambda *args: [])
    result = bulletin.build_upcoming(today, league="en.pl", days=7, store_factory=FakeStore)
    assert result["coverage"] == [{"league_id": "en.pl",
        "status": "NO_VERIFIED_ARCHIVE_FIXTURES", "archived_matches": 0,
        "days_with_fixtures": 0, "requested_days": 7, "calendar_complete": False}]
