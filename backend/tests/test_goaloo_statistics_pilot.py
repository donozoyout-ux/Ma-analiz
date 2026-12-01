"""Offline tests for the v3.9 Goaloo statistics pilot. No live network."""
from datetime import date, datetime, timezone

import pytest

from app.jobs.goaloo_statistics_pilot import (
    DATASET, DAY_ISTANBUL, MAX_MATCHES, SEASON, _manifest_key, _normalize_match_rows,
    _stat_cell, _day_match_decisions, archive_rows,
)
from app.storage.r2 import InMemoryObjectStore


def test_stat_cell_returns_null_when_absent():
    cell = _stat_cell([], "Corner Kicks")
    assert cell.home is None and cell.away is None


def test_stat_cell_returns_values_when_present():
    stats = [{"name": "Yellow Cards", "home_value": 3, "away_value": 0}]
    cell = _stat_cell(stats, "Yellow Cards")
    assert cell.home == 3 and cell.away == 0


def test_stat_cell_partial_missing():
    stats = [{"name": "Red Cards", "home_value": 1, "away_value": None}]
    cell = _stat_cell(stats, "Red Cards")
    assert cell.home == 1 and cell.away is None


def test_manifest_key_derivation():
    assert _manifest_key("a/b/c.parquet") == "a/b/c.manifest.json"


def test_archive_rows_idempotent_reuse():
    store = InMemoryObjectStore()
    key = f"{DATASET}/season={SEASON}/league=de.bl1/date={DAY_ISTANBUL.isoformat()}.parquet"
    rows = [{"provider_match_id": "1", "home_team": "A", "away_team": "B",
             "corner_kicks_home": 4, "corner_kicks_away": 4,
             "yellow_cards_home": 3, "yellow_cards_away": 0,
             "red_cards_home": 0, "red_cards_away": 1,
             "observed_at": "2026-12-01T00:00:00+00:00"}]
    first = archive_rows(store, key, rows, "2026-12-01T00:00:00+00:00")
    assert first["status"] == "ARCHIVED"
    assert first["row_count"] == 1
    assert first["sha256"]
    assert store.object_exists(key)
    # Manifest present and hash-stable.
    manifest = store.get_object(_manifest_key(key)).decode("utf-8")
    assert '"row_count": 1' in manifest
    assert '"odds_status": "BLOCKED_BY_ROBOTS_AJAX"' in manifest
    # Re-archive identical -> reused, not overwritten.
    second = archive_rows(store, key, rows, "2026-12-01T00:00:00+00:00")
    assert second["status"] == "IDEMPOTENT_REUSED"
    assert second["overwritten"] is False
    assert second["sha256"] == first["sha256"]


def test_archive_rows_conflict_guard():
    store = InMemoryObjectStore()
    key = f"{DATASET}/season={SEASON}/league=de.bl1/date={DAY_ISTANBUL.isoformat()}.parquet"
    rows = [{"provider_match_id": "1", "home_team": "A", "away_team": "B",
             "corner_kicks_home": None, "corner_kicks_away": None,
             "yellow_cards_home": None, "yellow_cards_away": None,
             "red_cards_home": None, "red_cards_away": None,
             "observed_at": "2026-12-01T00:00:00+00:00"}]
    archive_rows(store, key, rows, "2026-12-01T00:00:00+00:00")
    conflicting = [dict(rows[0], red_cards_home=999)]
    with pytest.raises(RuntimeError, match="Conflicting archive object exists"):
        archive_rows(store, key, conflicting, "2026-12-01T00:00:00+00:00")


def test_normalize_match_rows_nulls_when_no_stats():
    matches = [{"provider_match_id": "1", "league_id": "8", "league_name": "German Bundesliga",
                "season": "2026-2027", "home_team": "A", "away_team": "B",
                "start_time": datetime(2026, 11, 28, 14, 30),
                "status": "FINISHED", "source_score": "0-0", "source_url": "https://x"}]
    stats_map = {}
    decisions = {}
    rows = _normalize_match_rows(matches, stats_map, decisions, "2026-12-01T00:00:00+00:00")
    assert len(rows) == 1
    r = rows[0]
    assert r["corner_kicks_home"] is None and r["corner_kicks_away"] is None
    assert r["yellow_cards_home"] is None and r["yellow_cards_away"] is None
    assert r["red_cards_home"] is None and r["red_cards_away"] is None
    assert r["odds_status"] == "BLOCKED_BY_ROBOTS_AJAX"
    assert r["licence"] == "NOT_VERIFIED"
    assert r["observed_at"] == "2026-12-01T00:00:00+00:00"


def test_pilot_constants():
    assert DAY_ISTANBUL == date(2026, 11, 28)
    assert MAX_MATCHES == 5
    assert SEASON == "2026-2027"
    assert DATASET == "goaloo-statistics"


def test_match_decisions_reject_naive_kickoff_instead_of_raising():
    goaloo = [{"provider_match_id": "3018881", "home_team": "FSV Mainz 05",
               "away_team": "Union Berlin", "start_time": datetime(2026, 11, 28, 14, 30)}]
    openliga = [{"provider_match_id": "83250", "home_team": "1. FSV Mainz 05",
                 "away_team": "1. FC Union Berlin",
                 "start_time": datetime(2026, 11, 28, 14, 30, tzinfo=timezone.utc)}]
    result = _day_match_decisions(goaloo, openliga)
    assert result["3018881"]["status"] == "NO_MATCH"
