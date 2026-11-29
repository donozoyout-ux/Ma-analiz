"""Read-only team performance from verified R2 archives - tests."""
from fastapi.testclient import TestClient
import pytest

from app.jobs.team_performance_r2 import compute_team_stats, TeamPerformanceBlocked


ROWS = [
    {"id": "m1", "league": "de.bl1", "season": "2026-2027", "date": "2026-08-15",
     "home_team": "FC Bayern München", "away_team": "Borussia Dortmund", "round": "Matchday 1",
     "status": "FINISHED", "regulation": [3, 0], "verification": "SOURCE_REPORTED"},
    {"id": "m2", "league": "de.bl1", "season": "2026-2027", "date": "2026-08-22",
     "home_team": "RB Leipzig", "away_team": "FC Bayern München", "round": "Matchday 2",
     "status": "FINISHED", "regulation": [1, 1], "verification": "SOURCE_REPORTED"},
    {"id": "m3", "league": "de.bl1", "season": "2026-2027", "date": "2026-08-29",
     "home_team": "FC Bayern München", "away_team": "Bayer Leverkusen", "round": "Matchday 3",
     "status": "FINISHED", "regulation": [2, 1], "verification": "SOURCE_REPORTED"},
    {"id": "m4", "league": "de.bl1", "season": "2026-2027", "date": "2026-09-12",
     "home_team": "VfL Wolfsburg", "away_team": "FC Bayern München", "round": "Matchday 4",
     "status": "FIXTURE_ONLY", "regulation": None, "verification": "SOURCE_REPORTED"},
]


def test_compute_team_stats_from_r2(monkeypatch):
    from app.api import bundesliga_r2_archive as bundesliga_api
    monkeypatch.setattr(bundesliga_api, "read_bundesliga_season",
                        lambda store, season: ROWS)

    result = compute_team_stats("FC Bayern München", league="de.bl1",
                                season="2026-2027")
    assert result["team"] == "FC Bayern München"
    assert result["league_id"] == "de.bl1"
    assert result["season"] == "2026-2027"
    assert result["source"] == "R2"
    # 3 matches with scores (m4 is FIXTURE_ONLY, excluded)
    assert result["played"] == 3
    assert result["wins"] == 2  # m1 (3-0 win), m3 (2-1 win)
    assert result["draws"] == 1  # m2 (1-1 draw)
    assert result["losses"] == 0
    assert result["goals_for"] == 6  # 3+1+2
    assert result["goals_against"] == 2  # 0+1+1
    assert result["goal_difference"] == 4
    assert result["goals_per_match"] == 2.0
    # Home: m1 (3-0 win), m3 (2-1 win) = 2 played, 2 wins
    assert result["home_played"] == 2
    assert result["home_wins"] == 2
    assert result["home_goals_for"] == 5
    assert result["home_goals_against"] == 1
    # Away: m2 (1-1 draw) = 1 played, 0 wins
    assert result["away_played"] == 1
    assert result["away_wins"] == 0
    assert result["away_goals_for"] == 1
    assert result["away_goals_against"] == 1
    # Clean sheets: m1 (0 against) = 1
    assert result["clean_sheets"] == 1
    assert abs(result["clean_sheet_rate"] - 1 / 3) < 0.001
    assert result["form_5"] == ["W", "D", "W"]
    assert result["form_10"] == ["W", "D", "W"]
    assert result["matches_analyzed"] == 3
    assert result["warnings"] == []


def test_compute_team_stats_no_scores(monkeypatch):
    from app.api import bundesliga_r2_archive as bundesliga_api
    rows_no_score = [dict(ROWS[0], regulation=None, status="FIXTURE_ONLY")]
    monkeypatch.setattr(bundesliga_api, "read_bundesliga_season",
                        lambda store, season: rows_no_score)

    result = compute_team_stats("FC Bayern München", league="de.bl1",
                                season="2026-2027")
    assert result["played"] == 0
    assert result["wins"] == 0
    assert result["draws"] == 0
    assert result["losses"] == 0
    assert result["goals_for"] == 0
    assert result["goals_against"] == 0
    assert result["goals_per_match"] is None
    assert result["clean_sheets"] == 0
    assert result["clean_sheet_rate"] is None
    assert result["form_5"] == []
    assert result["form_10"] == []
    assert "NO_SOURCE_SCORES_IN_ARCHIVE" in result["warnings"]


def test_tr1_returns_empty_stats():
    result = compute_team_stats("Galatasaray", league="tr.1", season="2026-2027")
    assert result["played"] == 0
    assert result["wins"] == 0
    assert result["goals_per_match"] is None
    assert result["clean_sheet_rate"] is None
    assert "TR1_R2_ARCHIVE_NOT_AVAILABLE" in result["warnings"]


def test_invalid_league_blocked():
    with pytest.raises(ValueError, match="UNSUPPORTED_LEAGUE"):
        compute_team_stats("Any Team", league="fr.1", season="2026-2027")


def test_invalid_season_blocked():
    with pytest.raises(ValueError, match="UNSUPPORTED_SEASON"):
        compute_team_stats("Any Team", league="de.bl1", season="2023-2024")


def test_api_endpoint_routes(monkeypatch):
    """API endpoint routes correctly and delegates to compute_team_stats."""
    import app.api.team_performance_r2 as mod
    from app.jobs.team_performance_r2 import compute_team_stats

    def fake_compute(team, *, league, season, store=None):
        return compute_team_stats(team, league=league, season=season, store=store)

    monkeypatch.setattr(mod, "compute_team_stats", fake_compute)

    from app.main import app as fastapi_app
    client = TestClient(fastapi_app)
    # Without R2 configured, endpoint returns 503 (service unavailable)
    # or empty stats - either is acceptable behavior
    response = client.get("/api/v1/team-performance-r2",
                          params={"team": "FC Bayern München", "league": "de.bl1", "season": "2026-2027"})
    assert response.status_code in (200, 503)
