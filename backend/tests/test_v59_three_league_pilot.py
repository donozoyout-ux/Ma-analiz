from unittest.mock import Mock
from datetime import date
from app.jobs import v59_three_league_pilot as pilot


def test_discovery_and_license_gate(tmp_path):
    provider = Mock()
    provider.list_leagues.return_value = [
        {"id": "91", "country": "Portugal", "name": "Primeira Liga"},
        {"id": "92", "country": "Netherlands", "name": "Eredivisie"},
        {"id": "93", "country": "Scotland", "name": "Premiership"},
    ]
    names = {"91": "SL Benfica", "92": "PSV Eindhoven", "93": "Celtic FC"}
    provider.list_teams.side_effect = lambda league_id: [
        {"id": str(int(league_id)+100), "league_id": league_id, "name": names[league_id]}]
    provider.list_seasons.return_value = [{"name": "2026-2027"}]
    provider.quota_status.return_value = {"remaining": 78}
    result = pilot.pilot(provider, {}, tmp_path, date(2026, 12, 8))
    assert len(result["results"]) == 3
    assert all(r["status"] == "LICENSE_REVIEW_REQUIRED" for r in result["results"])
    provider.list_events_all.assert_not_called()
    assert list(tmp_path.iterdir()) == []


def test_dry_run(monkeypatch):
    monkeypatch.setattr(pilot, "BzzoiroProvider", lambda **kw: (_ for _ in ()).throw(AssertionError("network")))
    assert pilot.main([]) == 0


def test_event_identity_fallback_and_conflict():
    from app.jobs.dynamic_team_identity import resolve
    provider = Mock()
    seasons = [{"id": "8", "year": 2026, "start_date": "2026-07-01"}]
    provider.list_teams.return_value = [{"id": "44", "name": "Benfica", "league_id": None}]
    provider.list_events_all.return_value = [
        {"league_id": 2, "home_team": {"id": 44, "name": "Benfica"}, "away_team": {"id": 5, "name": "Other"}}]
    result = resolve(provider, "2", {"benfica"}, seasons=seasons)
    assert result == [{"id": "44", "name": "Benfica", "league_id": "2", "evidence": "LEAGUE_SEASON_EVENT"}]
    provider.list_events_all.return_value.append(
        {"league_id": 2, "home_team_id": 45, "home_team": "Benfica"})
    assert resolve(provider, "2", {"benfica"}, seasons=seasons) == []
    provider.list_events_all.return_value = [{"league_id": 3, "home_team_id": 44, "home_team": "Benfica"}]
    assert resolve(provider, "2", {"benfica"}, seasons=seasons) == []


def test_missing_membership_not_inferred_from_filter():
    from app.jobs.dynamic_team_identity import resolve
    provider = Mock()
    provider.list_teams.return_value = [{"id": "44", "name": "Benfica", "league_id": None}]
    assert resolve(provider, "2", {"benfica"}) == []
