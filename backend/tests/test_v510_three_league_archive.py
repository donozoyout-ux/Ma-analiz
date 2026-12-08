from datetime import date, datetime, timezone
from unittest.mock import Mock
import hashlib
import json
import pytest
from app.jobs import v510_three_league_archive as job
from app.providers.bzzoiro import BzzoiroProvider
from app.providers.base import ProviderRateLimited


def fixture():
    return {"id": 7, "league_id": 2, "season_id": 304, "home_team": "Benfica",
            "away_team": "Other", "home_team_id": 37, "away_team_id": 40,
            "event_date": "2024-09-01T18:00:00Z", "status": "FINISHED",
            "home_score": 1, "away_score": 0}


def provider():
    p = Mock()
    p.list_seasons.return_value = [{"id": "304", "league_id": "2", "year": 2024}]
    p.list_events_all.return_value = [fixture()]
    p.normalize_event.side_effect = BzzoiroProvider.normalize_event.__get__(p)
    p.name = "bzzoiro"
    p.base_url = "https://sports.bzzoiro.com/api/v2/"
    p.get_event_statistics.return_value = {"event_id": 7, "stats": {
        "home": {"corners": 4, "red_cards": 0}, "away": {"corners": 3, "red_cards": 0}}}
    p.enrich_from_statistics.side_effect = BzzoiroProvider.enrich_from_statistics
    return p


APPROVAL = {"source": "bzzoiro", "league_id": "2", "approved": True,
            "license_url": job.LICENSE_URL, "review_reference": "synthetic", "scope": "isolated_bulk_2024_2027"}


def run(p, output, **kwargs):
    args = dict(league="2", year=2024, before=date(2026,12,8),
                approval=APPROVAL, pilot_rows={}, output=output)
    args.update(kwargs)
    return job.collect_partition(p, **args)


def test_plan_is_offline(monkeypatch):
    monkeypatch.setattr(job, "BzzoiroProvider", lambda **kw: pytest.fail("provider"))
    assert job.main([]) == 0
    assert job.plan()["partitions"] == 9


def test_resume_and_missing(tmp_path):
    p = provider()
    first = run(p, tmp_path)
    assert first["matches"] == 1
    assert first["coverage"]["home_red_cards"] == 1
    assert first["coverage"]["home_yellow_cards"] == 0
    second = run(p, tmp_path)
    assert second["fetched_this_run"] == 0
    assert p.get_event_statistics.call_count == 1
    assert second["artifact"] == first["artifact"]


def test_wrong_season_blocks(tmp_path):
    p = provider()
    p.list_events_all.return_value = [{**fixture(), "season_id": 305}]
    assert run(p, tmp_path)["status"] == "VALIDATION_BLOCKED"
    p.get_event_statistics.assert_not_called()


def test_license_before_network(tmp_path):
    p = provider()
    with pytest.raises(ValueError, match="LICENSE"):
        run(p, tmp_path, approval={})
    assert not p.mock_calls


def test_pilot_reuse(tmp_path):
    p = provider()
    row = job.normalized(p, fixture(), "2", "304", 2024, date(2025,7,1))
    row.update({field: 0 for field in job.FIELDS})
    result = run(p, tmp_path, pilot_rows={"7": row})
    assert result["reused_this_run"] == 1
    p.get_event_statistics.assert_not_called()


def test_tampered_checkpoint(tmp_path):
    p = provider()
    run(p, tmp_path)
    path = next((tmp_path / "2" / "304" / "2026-12-08").glob("*.json"))
    path.write_text("{}")
    with pytest.raises(ValueError, match="CHECKPOINT_HASH"):
        run(p, tmp_path)


def test_pilot_hash_mismatch(tmp_path):
    _, digest, _ = job.PILOT["2"]
    (tmp_path / (digest + ".json")).write_text("{}")
    with pytest.raises(ValueError, match="PILOT_HASH"):
        job.verify_pilot(tmp_path)


def test_quota_arithmetic_and_bulk_scope():
    plan = job.plan()
    assert plan["total_estimate"] == 2035
    assert plan["estimated_total_requests_full_reuse"] == 2005
    assert plan["estimated_total_requests_no_reuse"] == 2065
    assert not job.bulk_approved({k: v for k, v in APPROVAL.items() if k != "scope"}, "2")


def test_pilot_only_approval_blocks_before_network(tmp_path):
    p = provider()
    with pytest.raises(ValueError, match="BULK_LEAGUE_LICENSE"):
        run(p, tmp_path, approval={k: v for k, v in APPROVAL.items() if k != "scope"})
    assert not p.mock_calls
