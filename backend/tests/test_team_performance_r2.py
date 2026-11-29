"""Read-only team performance from verified R2 archives - tests.

Covers Bundesliga (de.bl1), Premier League (en.pl), La Liga (es.1)
and Turkish Süper Lig (tr.1) with separate regression tests.
"""
from fastapi.testclient import TestClient
import pytest

from app.jobs.team_performance_r2 import compute_team_stats, TeamPerformanceBlocked


ROWS_DE = [
    {"id": "m1", "league": "de.bl1", "season": "2026-2027", "date": "2026-08-15",
     "home_team": "FC Bayern München", "away_team": "Borussia Dortmund", "round": "Matchday 1",
     "status": "FINISHED", "regulation": [3, 0], "verification": "SOURCE_REPORTED"},
    {"id": "m2", "league": "de.bl1", "season": "2026-2027", "date": "2026-08-22",
     "home_team": "RB Leipzig", "away_team": "FC Bayern München", "round": "Matchday 2",
     "status": "FINISHED", "regulation": [1, 1], "verification": "SOURCE_REPORTED"},
]


ROWS_EN = [
    {"id": "m1", "league": "en.pl", "season": "2026-2027", "date": "2026-08-15",
     "home_team": "Manchester City", "away_team": "Arsenal", "round": "Matchday 1",
     "status": "FINISHED", "regulation": [2, 1], "verification": "SOURCE_REPORTED"},
]


ROWS_ES = [
    {"id": "m1", "league": "es.1", "season": "2026-2027", "date": "2026-08-15",
     "home_team": "Real Madrid", "away_team": "Barcelona", "round": "Matchday 1",
     "status": "FINISHED", "regulation": [1, 2], "verification": "SOURCE_REPORTED"},
]


ROWS_TR_2024_25 = [
    {"id": "m1", "league": "tr.1", "season": "2024-2025", "date": "2024-08-09",
     "home_team": "Galatasaray", "away_team": "Fenerbahçe", "round": "1. Hafta",
     "status": "FINISHED", "regulation": [2, 1], "verification": "SOURCE_REPORTED"},
    {"id": "m2", "league": "tr.1", "season": "2024-2025", "date": "2024-08-16",
     "home_team": "Beşiktaş", "away_team": "Galatasaray", "round": "2. Hafta",
     "status": "FINISHED", "regulation": [0, 0], "verification": "SOURCE_REPORTED"},
]


ROWS_TR_2025_26 = [
    {"id": "m1", "league": "tr.1", "season": "2025-2026", "date": "2025-08-08",
     "home_team": "Galatasaray", "away_team": "Beşiktaş", "round": "1. Hafta",
     "status": "FINISHED", "regulation": [3, 0], "verification": "SOURCE_REPORTED"},
]


class FakeStore:
    """Minimal in-memory store for testing."""
    def __init__(self, rows_by_key):
        self._rows_by_key = rows_by_key
        self.bucket = "sdfgdsgdg"
        self.client = type("C", (), {"close": lambda: None})()

    def list_objects(self, prefix=""):
        return []

    def head_object(self, key):
        return None

    def get_object(self, key):
        return b""


# ── Bundesliga regression tests ──────────────────────────────────────────

def test_bundesliga_stats_from_r2(monkeypatch):
    from app.api import bundesliga_r2_archive as bundesliga_api
    monkeypatch.setattr(bundesliga_api, "read_bundesliga_season",
                        lambda store, season: ROWS_DE)

    result = compute_team_stats("FC Bayern München", league="de.bl1",
                                season="2026-2027")
    assert result["team"] == "FC Bayern München"
    assert result["league_id"] == "de.bl1"
    assert result["season"] == "2026-2027"
    assert result["source"] == "R2"
    assert result["played"] == 2
    assert result["wins"] == 1  # m1 (3-0 win)
    assert result["draws"] == 1  # m2 (1-1 draw)
    assert result["losses"] == 0
    assert result["goals_for"] == 4  # 3+1
    assert result["goals_against"] == 1  # 0+1
    assert result["goal_difference"] == 3
    assert result["home_played"] == 1  # m1 at home
    assert result["home_wins"] == 1
    assert result["away_played"] == 1  # m2 away
    assert result["away_wins"] == 0
    assert result["form_5"] == ["D", "W"]  # newest first: m2 (D), m1 (W)
    assert result["matches_analyzed"] == 2
    assert result["warnings"] == []


def test_bundesliga_no_scores(monkeypatch):
    from app.api import bundesliga_r2_archive as bundesliga_api
    monkeypatch.setattr(bundesliga_api, "read_bundesliga_season",
                        lambda store, season: [])

    result = compute_team_stats("FC Bayern München", league="de.bl1",
                                season="2026-2027")
    assert result["played"] == 0
    assert result["wins"] == 0
    assert result["goals_per_match"] is None
    assert "NO_SOURCE_SCORES_IN_ARCHIVE" in result["warnings"]


# ── Premier League regression tests ──────────────────────────────────────

def test_premier_league_stats_from_r2(monkeypatch):
    from app.api import es_en_r2_archive as es_en_api
    monkeypatch.setattr(es_en_api, "read_season",
                        lambda store, league, season: ROWS_EN)

    result = compute_team_stats("Manchester City", league="en.pl",
                                season="2026-2027")
    assert result["team"] == "Manchester City"
    assert result["league_id"] == "en.pl"
    assert result["season"] == "2026-2027"
    assert result["source"] == "R2"
    assert result["played"] == 1
    assert result["wins"] == 1  # 2-1 win
    assert result["draws"] == 0
    assert result["losses"] == 0
    assert result["goals_for"] == 2
    assert result["goals_against"] == 1
    assert result["goal_difference"] == 1
    assert result["home_played"] == 1
    assert result["home_wins"] == 1
    assert result["away_played"] == 0
    assert result["form_5"] == ["W"]
    assert result["form_10"] == ["W"]
    assert result["matches_analyzed"] == 1


# ── La Liga regression tests ─────────────────────────────────────────────

def test_la_liga_stats_from_r2(monkeypatch):
    from app.api import es_en_r2_archive as es_en_api
    monkeypatch.setattr(es_en_api, "read_season",
                        lambda store, league, season: ROWS_ES)

    result = compute_team_stats("Barcelona", league="es.1",
                                season="2026-2027")
    assert result["team"] == "Barcelona"
    assert result["league_id"] == "es.1"
    assert result["season"] == "2026-2027"
    assert result["source"] == "R2"
    assert result["played"] == 1
    assert result["wins"] == 1  # Barcelona won 2-1 away
    assert result["draws"] == 0
    assert result["losses"] == 0
    assert result["goals_for"] == 2
    assert result["goals_against"] == 1
    assert result["goal_difference"] == 1
    assert result["home_played"] == 0
    assert result["away_played"] == 1
    assert result["away_wins"] == 1
    assert result["form_5"] == ["W"]


# ── Süper Lig regression tests ───────────────────────────────────────────

def test_super_lig_2024_25_stats(monkeypatch):
    from app.api import tr_r2_archive as tr_api
    monkeypatch.setattr(tr_api, "read_turkish_season",
                        lambda store, season: ROWS_TR_2024_25)

    result = compute_team_stats("Galatasaray", league="tr.1",
                                season="2024-2025")
    assert result["team"] == "Galatasaray"
    assert result["league_id"] == "tr.1"
    assert result["season"] == "2024-2025"
    assert result["source"] == "R2"
    assert result["played"] == 2
    assert result["wins"] == 1  # m1 (2-1 win)
    assert result["draws"] == 1  # m2 (0-0 draw)
    assert result["losses"] == 0
    assert result["goals_for"] == 2
    assert result["goals_against"] == 1
    assert result["goal_difference"] == 1
    assert result["home_played"] == 1  # m1 at home
    assert result["home_wins"] == 1
    assert result["away_played"] == 1  # m2 away
    assert result["away_wins"] == 0
    assert result["form_5"] == ["D", "W"]
    assert result["matches_analyzed"] == 2


def test_super_lig_2025_26_stats(monkeypatch):
    from app.api import tr_r2_archive as tr_api
    monkeypatch.setattr(tr_api, "read_turkish_season",
                        lambda store, season: ROWS_TR_2025_26)

    result = compute_team_stats("Galatasaray", league="tr.1",
                                season="2025-2026")
    assert result["team"] == "Galatasaray"
    assert result["league_id"] == "tr.1"
    assert result["season"] == "2025-2026"
    assert result["played"] == 1
    assert result["wins"] == 1
    assert result["form_5"] == ["W"]


def test_super_lig_unsupported_season_blocked():
    """tr.1 does not support 2026-2027 — must raise UNSUPPORTED_TR_SEASON."""
    with pytest.raises(ValueError, match="UNSUPPORTED_TR_SEASON"):
        compute_team_stats("Galatasaray", league="tr.1",
                           season="2026-2027")


def test_new_leagues_empty_stats():
    """New leagues (fr.1, it.1, be.1) have no verified R2 archive -> empty stats."""
    for league in ("fr.1", "it.1", "be.1"):
        result = compute_team_stats("Test Team", league=league, season="2026-2027")
        assert result["played"] == 0
        assert result["wins"] == 0
        assert result["league_id"] == league
        assert "R2_ARCHIVE_UNAVAILABLE" in result["warnings"][0] or result["warnings"][0] == "NO_SOURCE_SCORES_IN_ARCHIVE"


def test_new_league_2027_2028_empty():
    """2027-2028 season has no source data -> safe empty state."""
    result = compute_team_stats("Test Team", league="fr.1", season="2027-2028")
    assert result["played"] == 0
    assert result["season"] == "2027-2028"


def test_super_lig_no_scores(monkeypatch):
    from app.api import tr_r2_archive as tr_api
    monkeypatch.setattr(tr_api, "read_turkish_season",
                        lambda store, season: [])

    result = compute_team_stats("Galatasaray", league="tr.1",
                                season="2024-2025")
    assert result["played"] == 0
    assert result["wins"] == 0
    assert result["goals_per_match"] is None
    assert "NO_SOURCE_SCORES_IN_ARCHIVE" in result["warnings"]


# ── Validation / error handling ──────────────────────────────────────────

def test_invalid_league_blocked():
    with pytest.raises(ValueError, match="UNSUPPORTED_LEAGUE"):
        compute_team_stats("Any Team", league="nl.1", season="2026-2027")


def test_invalid_season_blocked():
    with pytest.raises(ValueError, match="UNSUPPORTED_SEASON"):
        compute_team_stats("Any Team", league="de.bl1", season="2023-2024")


def test_invalid_team_blocked():
    with pytest.raises(ValueError, match="INVALID_TEAM"):
        compute_team_stats("", league="de.bl1", season="2026-2027")


def test_r2_read_error_propagates(monkeypatch):
    """R2 read errors (missing objects, checksum mismatch) propagate as
    ValueError and are NOT confused with empty data."""
    from app.api import bundesliga_r2_archive as bundesliga_api
    monkeypatch.setattr(bundesliga_api, "read_bundesliga_season",
                        lambda store, season: (_ for _ in ()).throw(
                            ValueError("SLICE_SHA256_MISMATCH")))

    with pytest.raises(ValueError, match="SLICE_SHA256_MISMATCH"):
        compute_team_stats("FC Bayern München", league="de.bl1",
                           season="2026-2027")
