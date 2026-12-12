"""Offline provider pilot contract tests; no real requests or source claims."""
from datetime import datetime, timezone
from copy import deepcopy

import pytest

from app.jobs.v66_provider_pilot import pilot
from app.providers.bzzoiro import BzzoiroProvider

NOW = datetime(2026, 12, 12, 20, tzinfo=timezone.utc)
KICK = datetime(2026, 12, 12, 14, 30, tzinfo=timezone.utc)


class OpenSource:
    def get_competition_window(self, shortcut, start, end):
        assert shortcut == "bl1" and start == end == NOW.date()
        return [{"provider_match_id": "100", "league_id": "de.bl1", "season": "2026-2027",
                 "start_time": KICK, "status": "FINISHED", "score": [2, 1],
                 "home_team": "FC Bayern München", "away_team": "1. FC Köln"}]


class BzzSource:
    name = "bzzoiro"
    base_url = "https://sports.bzzoiro.com/api/v2/"
    normalize_event = BzzoiroProvider.normalize_event
    enrich_from_statistics = staticmethod(BzzoiroProvider.enrich_from_statistics)

    def __init__(self):
        self.event = {"id": 200, "league_id": 5, "season_id": 1091,
                      "home_team": "FC Bayern München", "away_team": "1. FC Köln",
                      "event_date": KICK.isoformat(), "status": "finished",
                      "home_score": 2, "away_score": 1}
        self.stats = {"event_id": 200, "stats": {"home": {"corners": 6, "red_cards": 0},
                      "away": {"corners": 4, "red_cards": 0}}}
        self.calls = []

    def list_events(self, **kwargs):
        self.calls.append("list")
        return {"results": [deepcopy(self.event)], "next": None}

    def get_event(self, event_id):
        self.calls.append("detail")
        return deepcopy(self.event)

    def get_event_statistics(self, event_id):
        self.calls.append("stats")
        return deepcopy(self.stats)


def test_two_endpoints_agree_without_certification():
    b = BzzSource()
    report = pilot(OpenSource(), b, NOW.date(), "100", clock=lambda: NOW)
    assert b.calls == ["list", "detail", "stats"]
    assert report["score"] == [2, 1]
    assert report["technical"]["corners"] == [6, 4]
    assert report["technical"]["red_cards"] == [0, 0]
    assert report["technical"]["yellow_cards"] is None
    assert report["publishable"] is report["independent_upstream_verified"] is False
    assert report["production_r2_write"] == 0


def test_score_disagreement_stops_before_statistics():
    b = BzzSource()
    b.event["home_score"] = 3
    with pytest.raises(ValueError, match="SOURCE_SCORE_CONFLICT"):
        pilot(OpenSource(), b, NOW.date(), "100", clock=lambda: NOW)
    assert b.calls == ["list", "detail"]


def test_stats_id_conflict_is_rejected():
    b = BzzSource()
    b.stats["event_id"] = 201
    with pytest.raises(ValueError, match="BZZOIRO_STATISTICS_ID_UNVERIFIED"):
        pilot(OpenSource(), b, NOW.date(), "100", clock=lambda: NOW)
