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
