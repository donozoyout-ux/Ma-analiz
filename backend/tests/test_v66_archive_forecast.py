"""Synthetic regression fixtures only; never report these as live performance."""
from datetime import datetime, timedelta, timezone

import pytest

from app.analysis.v66_archive_forecast import build_forecast
from app.storage.r2_daily import prepare

NOW = datetime(2026, 12, 12, 9, tzinfo=timezone.utc)
DAY = NOW.date()


def setup():
    fixture = {"id": "test-fixture", "league_id": "de.bl1", "season": "2026-2027",
               "home_team": "Offline H", "away_team": "Offline A", "date": DAY.isoformat(),
               "source": "Offline test", "source_match_id": "test-fixture",
               "source_url": "https://example.invalid/fixture", "licence": "offline test",
               "licence_url": "https://example.invalid/licence", "status": "SCHEDULED",
               "score": None, "kickoff_time": (NOW+timedelta(hours=6)).isoformat(),
               "source_observed_at": NOW.isoformat()}
    bulletin = prepare(DAY, {"day": DAY.isoformat(), "matches": [fixture],
                       "failures": [], "blocked_leagues": []}, NOW)
    rows = []
    for i in range(1, 9):
        kickoff = NOW-timedelta(days=i, hours=3)
        rows.append({"league": "de.bl1", "season": "2026-2027", "date": kickoff.date().isoformat(),
                     "provider_match_id": str(i), "home_team": "Offline H", "away_team": "Offline A",
                     "home_provider_team_id": 10001, "away_provider_team_id": 10002,
                     "status": "FINISHED", "regulation": (3, 1), "kickoff_utc": kickoff,
                     "observed_at": kickoff+timedelta(hours=2),
                     "technical_observed_at": kickoff+timedelta(hours=2),
                     "corners": (7, 4), "yellow_cards": (2, 1), "red_cards": (0, 0)})
    return fixture, bulletin, rows


def test_real_calculation_and_no_target_or_future_leakage():
    fixture, bulletin, rows = setup()
    first = build_forecast(fixture, rows, "a"*64, bulletin, now=NOW)
    assert first["publishable"] is False
    assert first["team_samples"] == [8, 8]
    assert first["output"]["1X2"][0] > first["output"]["1X2"][2]
    assert first["output"]["1X2"] != [1/3]*3
    assert "CORNERS_OVER_9.5" in first["output"]
    target = {**rows[0], "date": DAY.isoformat(), "regulation": (0, 99), "provider_match_id": "target"}
    delayed = {**rows[1], "observed_at": NOW+timedelta(seconds=1), "provider_match_id": "delayed"}
    assert build_forecast(fixture, rows+[target, delayed], "a"*64, bulletin, now=NOW) == first


def test_insufficient_history_and_late_technical():
    fixture, bulletin, rows = setup()
    assert build_forecast(fixture, rows[:4], "a"*64, bulletin, now=NOW) is None
    for row in rows:
        row["technical_observed_at"] = NOW+timedelta(seconds=1)
    forecast = build_forecast(fixture, rows, "a"*64, bulletin, now=NOW)
    assert set(forecast["output"]) == {"1X2", "OVER_2_5", "BTTS"}


def test_bulletin_mismatch_and_kickoff_guard():
    fixture, bulletin, rows = setup()
    with pytest.raises(ValueError, match="FORECAST_FIXTURE_CONFLICT"):
        build_forecast({**fixture, "home_team": "Wrong"}, rows, "a"*64, bulletin, now=NOW)
    assert build_forecast(fixture, rows, "a"*64, bulletin,
                          now=NOW+timedelta(hours=6)) is None
