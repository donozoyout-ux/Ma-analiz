"""Synthetic read-only regression for the actual daily-match cup route."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from app.api import cup_archive_analysis as archive
from app.api import daily_prediction as daily

NOW = datetime(2026, 12, 8, 12, tzinfo=ZoneInfo("Europe/Istanbul"))
SELECTION = ("uefa.cl", "2026-2027", date(2026, 12, 8),
             "barcelona", "manchester city", "fixture:openligadb:123")


def fixture_rows(league, season):
    if season != "2026-2027":
        return []
    name, pid = ("FC Barcelona", 44) if league == "es.1" else ("Manchester City FC", 12)
    rows = []
    for i in range(24):
        home = i % 2 == 0
        rows.append({"id": f"{league}-{i}", "date": (NOW.date()-timedelta(days=i+1)).isoformat(),
                     "league": league, "season": season, "home_team": name if home else "Opponent",
                     "away_team": "Opponent" if home else name,
                     "home_provider_team_id": pid if home else 9000+i,
                     "away_provider_team_id": 9000+i if home else pid,
                     "regulation": (2, 1), "observed_at": NOW-timedelta(hours=1),
                     "corners": (6, 4), "yellow_cards": (2, 1), "red_cards": (0, 0)})
    return rows


@pytest.mark.parametrize("size", [5, 10, 20])
@pytest.mark.parametrize("scope", ["all", "domestic"])
def test_cup_daily_route_uses_both_domestic_leagues(monkeypatch, size, scope):
    monkeypatch.setattr(archive, "load", fixture_rows)
    monkeypatch.setattr(daily, "cup_analysis", lambda *a: pytest.fail("legacy provider path"))
    monkeypatch.setattr(daily, "cup_archive_analysis",
                        lambda selection, now, scope, last: archive.cup_archive_analysis(selection, NOW, scope, last))
    result = daily.daily_match(SELECTION, scope=scope, last=size)
    assert result["european_history_status"] == "NOT_AVAILABLE"
    assert result["mode"] == "current" and result["scope"] == scope
    assert result["source_evidence"]["fixture_verification"] == "NOT_PERFORMED"
    assert {t["domestic_league"] for t in result["teams"]} == {"es.1", "en.pl"}
    for team in result["teams"]:
        assert team["coverage"]["used"] == size
        assert team["windows"][str(size)]["matches"] == size
        assert team["technical_windows"][str(size)]["corners_for"]["sample_size"] == size
        assert team["technical_windows"][str(size)]["red_cards"]["average"] == 0
        assert team["technical_venue_windows"][str(size)]["home"]["corners_for"]["sample_size"] == min(size, 12)
        assert team["european_matches"] == 0


def test_european_only_does_not_read_domestic(monkeypatch):
    monkeypatch.setattr(archive, "load", lambda *a: pytest.fail("domestic read"))
    result = archive.cup_archive_analysis(SELECTION, NOW, "european", 20)
    assert result["status"] == "INSUFFICIENT_DATA"
    assert result["assessment"] is None
    assert all(t["coverage"]["used"] == 0 for t in result["teams"])



def test_enabled_cup_archive_is_descriptive_and_cannot_produce_prediction(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(archive, "get_settings", lambda: SimpleNamespace(v6_cc0_reader_enabled=True))
    calls = []

    def load(league, season, *, staged_scope=False):
        calls.append((league, staged_scope))
        if season != "2024-2025":
            return []
        return [{"id": "cup-verified-object", "date": "2025-04-01", "league": league,
                 "home_team": "barcelona", "away_team": "manchester city", "regulation": None,
                 "reported_score": [1, 0], "observed_at": None, "archive_evidence": "CC0_SOURCE_REPORTED"}]

    monkeypatch.setattr(archive, "load", load)
    result = archive.cup_archive_analysis(SELECTION, NOW, "european", 5)
    assert all(league == "uefa.cl" and staged for league, staged in calls)
    assert result["european_history_status"] == "SOURCE_REPORTED"
    assert result["assessment"] is None
    for team in result["teams"]:
        assert team["european_matches"] == 0 and team["european_reported_matches"] == 1
        assert team["cc0_european_descriptive"]["publishable_prediction"] is False
