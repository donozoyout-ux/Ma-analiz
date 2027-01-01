"""V110 tick expansion: display-scope leagues enter the signed saved state.

Account-holder request 2027-01-01. The daily tick now collects the 18 V110
leagues alongside the core seven and the UEFA cups; the release inspect gate
resolves identities through scope() instead of the OpenFootball source_block.
"""
from datetime import date
from uuid import NAMESPACE_URL, uuid5

import pytest

from app.jobs import v666_daily as daily
from app.storage import v68


def event(league_native, season_id, *, mid=4242, when="2027-01-02T15:00:00Z"):
    return dict(id=mid, league_id=league_native, season_id=season_id,
                home_team="Home", away_team="Away", home_team_id=10001, away_team_id=10002,
                status="notstarted", event_date=when)


class Feed:
    base_url = "https://example.invalid/"

    def __init__(self, extra=None):
        self.extra = extra or {}

    def list_events(self, *, league_id, date_from, date_to, limit):
        row = self.extra.get(league_id)
        return dict(results=[row] if row else [], count=1 if row else 0, next=None)


def test_v110_leagues_enter_the_bulletin():
    feed = Feed({"89": event(89, 1848, mid=4242), "38": event(38, 1356, mid=4243),
                 "130": event(130, 2469, mid=4244)})
    reports, _ = daily.collect(feed, date(2027, 1, 1))
    by_league = {r["league_id"]: r for rep in reports for r in rep["matches"]}
    assert set(by_league) == {"fr.2", "es.2", "sco.2"}
    row = by_league["fr.2"]
    assert row["season"] == "2026-2027" and row["provider_season_id"] == 1848
    assert row["id"] == str(uuid5(NAMESPACE_URL, "ma-analiz/bzzoiro/match/4242"))
    # The core-seven tr.1 gate is untouched by the expansion.
    assert any(b["league_id"] == "tr.1" for rep in reports for b in rep["blocked_leagues"])


def test_v110_unmapped_or_mismatched_season_skips_quietly():
    # Wrong provider season id for a mapped (league, season): skip, never fail.
    feed = Feed({"89": event(89, 9999)})
    reports, _ = daily.collect(feed, date(2027, 1, 1))
    assert not [r for rep in reports for r in rep["matches"]]
    # Next season (2027-28) is not registered for V110 yet: skip, never fail.
    feed = Feed({"89": event(89, 1848, when="2027-08-15T15:00:00Z")})
    reports, _ = daily.collect(feed, date(2027, 8, 14))
    assert not [r for rep in reports for r in rep["matches"]]


def doc_with(league, season):
    mid = "4242"
    return {"matches": [dict(source="bzzoiro", licence="bzzoiro-v4", source_match_id=mid,
                             id=str(uuid5(NAMESPACE_URL, f"ma-analiz/bzzoiro/match/{mid}")),
                             league_id=league, season=season)],
            "predictions": {}, "analysis_version": "V6.7"}


def test_inspect_gate_resolves_expansion_identities():
    v68.inspect(doc_with("fr.2", "2026-2027"))
    v68.inspect(doc_with("at.1", "2026-2027"))
    v68.inspect(doc_with("uefa.cl", "2026-2027"))
    v68.inspect(doc_with("en.pl", "2026-2027"))
    with pytest.raises(ValueError, match="UNLICENSED_OR_INVALID_FIXTURE"):
        v68.inspect(doc_with("xx.1", "2026-2027"))
    with pytest.raises(ValueError, match="UNLICENSED_OR_INVALID_FIXTURE"):
        v68.inspect(doc_with("fr.2", "2027-2028"))
