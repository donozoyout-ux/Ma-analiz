"""Offline, fake provider only. No R2, SQL, or external network."""
from datetime import date, datetime, timezone
from unittest.mock import Mock

import pytest
from app.jobs import dynamic_team_history as job
from app.providers.bzzoiro import BzzoiroProvider

APPROVAL = {"source": "bzzoiro", "league_id": "99", "license_url": job.LICENSE_URL,
            "approved": True, "review_reference": "synthetic test approval"}


def provider():
    p = Mock()
    p.list_teams.return_value = [{"id": "44", "name": "Test Club", "league_id": "99"}]
    p.list_events_all.return_value = [
        {"id": str(i), "home_team_id": 44, "away_team_id": 50, "home_score": 1, "away_score": 0}
        for i in range(1, 22)]
    def normalize(raw):
        return {"provider_match_id": raw["id"], "league_id": "99", "status": "FINISHED",
                "kickoff_utc": datetime(2025, 1, int(raw["id"]), tzinfo=timezone.utc),
                "home_score": 1, "away_score": 0, "home_team": "Test Club", "away_team": "Opponent"}
    p.normalize_event.side_effect = normalize
    p.get_event_statistics.side_effect = lambda eid: {"event_id": eid, "stats": {
        "home": {"corners": 5, "red_cards": 0}, "away": {"corners": 4, "red_cards": 0}}}
    p.enrich_from_statistics.side_effect = BzzoiroProvider.enrich_from_statistics
    return p


def run(p, **kwargs):
    args = dict(league_id="99", team_id="44", team_name="Test Club",
                approval=APPROVAL, before=date(2025, 2, 1), window=20)
    args.update(kwargs)
    return job.collect(p, **args)


def test_planner():
    assert job.plan_missing(["A", "A", "B"], {"B": dict(scores=20, corners=20, yellow_cards=20, red_cards=20)}) == [
        {"team": "A", "gaps": dict(scores=20, corners=20, yellow_cards=20, red_cards=20),
         "status": "IDENTITY_AND_LICENSE_REVIEW_REQUIRED"}]


@pytest.mark.parametrize("size", [5, 10, 20])
def test_collect_windows_and_missing(size):
    p = provider()
    result = run(p, window=size)
    assert result["coverage"] == dict(scores=size, regulation_verified=0, corners=size, yellow_cards=0, red_cards=size)
    assert result["rows"][0]["provider_match_id"] == "21"
    assert result["rows"][0]["home_red_cards"] == 0
    assert result["rows"][0].get("home_yellow_cards") is None
    assert p.get_event_statistics.call_count == size
    assert result["promotion"] == "NO_GO"


def test_license_fails_before_io():
    p = provider()
    with pytest.raises(ValueError, match="LICENSE"):
        run(p, approval={})
    assert not p.mock_calls


def test_wrong_team_identity():
    p = provider()
    with pytest.raises(ValueError, match="IDENTITY"):
        run(p, team_name="Different")
    p.list_events_all.assert_not_called()


def test_duplicate_conflict():
    p = provider()
    p.list_events_all.return_value.append({**p.list_events_all.return_value[0], "away_team_id": 51})
    with pytest.raises(ValueError, match="DUPLICATE"):
        run(p)
    p.get_event_statistics.assert_not_called()


def test_stats_identity_conflict():
    p = provider()
    p.get_event_statistics.side_effect = lambda eid: {"event_id": "999"}
    with pytest.raises(ValueError, match="STATISTICS_EVENT_CONFLICT"):
        run(p)


def test_isolated_manifest(tmp_path):
    result = run(provider())
    first = job.write_isolated(result, tmp_path)
    assert first == job.write_isolated(result, tmp_path)
    assert len(list(tmp_path.iterdir())) == 1


def test_default_no_requests(monkeypatch):
    monkeypatch.setattr(job, "BzzoiroProvider", lambda **kw: pytest.fail("network"))
    assert job.main([]) == 0
