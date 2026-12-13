from datetime import datetime, timezone
import pytest
from app.jobs.v74_consensus_pilot import quota, match_identity, normalize

KICK = datetime(2030, 1, 2, tzinfo=timezone.utc)
NOW = datetime(2030, 1, 1, 12, tzinfo=timezone.utc)
EXPECTED = {"id": 10, "league_id": 5, "home_team_id": 79, "away_team_id": 80,
            "event_date": KICK.isoformat()}
HEADERS = {"RateLimit-Policy": '"football";q=7500;w=86400',
           "RateLimit": '"football";r=7000;t=43200'}


def test_free_quota_required():
    assert quota(HEADERS) == 7000
    for h in ({}, {**HEADERS, "RateLimit": '"football";r=1499;t=43200'},
              {**HEADERS, "RateLimit-Policy": '"football";q=10000;w=86400'},
              {**HEADERS, "RateLimit": '"tennis";r=7000;t=43200'}):
        with pytest.raises(ValueError):
            quota(h)


def test_verified_fixture_must_be_upcoming_and_exact():
    row = {**EXPECTED, "status": "upcoming"}
    assert match_identity(row, EXPECTED, NOW) == KICK
    for bad in ({"away_team_id": 81}, {"status": "live"}, {"replaced_by": 11},
                {"event_date": NOW.isoformat()}, {"id": 11}):
        with pytest.raises(ValueError):
            match_identity({**row, **bad}, EXPECTED, NOW)
    with pytest.raises(ValueError):
        match_identity(row, EXPECTED, KICK)


def test_observation_not_opening_or_closing_and_missing_not_zero():
    raw = {"event_id": 10, "last_update_at": NOW.isoformat(),
           "odds": {"home_win": 1.8, "draw": 3.5, "away_win": None, "btts_yes": 1.9}}
    row = normalize(raw, 10, KICK, NOW)
    assert row["odds"]["home_win"] == 1.8
    assert row["odds"]["away_win"] is None
    assert row["opening"] is None and row["closing"] is None
    assert row["publishable"] is False
    assert row["kind"] == "consensus_observation"
    for bad in ({"event_id": 11}, {"last_update_at": KICK.isoformat()},
                {"last_update_at": None}, {"odds": {"home_win": True}},
                {"odds": {"home_win": 1}}, {"odds": {"home_win": float("nan")}},
                {"odds": {}}, {"odds": {"home_win": "1.8"}}):
        with pytest.raises(ValueError):
            normalize({**raw, **bad}, 10, KICK, NOW)
    with pytest.raises(ValueError):
        normalize(raw, 10, KICK, KICK)
