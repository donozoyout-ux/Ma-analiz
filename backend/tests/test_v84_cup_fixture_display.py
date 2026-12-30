from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api import cup_fixture_display as cups, local_archive, public_views
# These tests remain deterministic when CI runs after the pinned season.
FIXED = datetime(2026, 12, 16, 12, tzinfo=cups.IST)


def raw(now=FIXED, **overrides):
    return dict(id=123, league_id=83, season_id=1606, home_team_id=42, away_team_id=43,
                home_team="Home", away_team="Away", event_date=(now+timedelta(days=1)).isoformat(),
                status="NOTSTARTED", home_score=0, away_score=0, **overrides) if not overrides else {
                    **raw(now), **overrides}


class Provider:
    def __init__(self, *args, **kwargs):
        self.calls = []
    def list_events(self, **kwargs):
        self.calls.append(kwargs)
        rows = [raw()] if kwargs["league_id"]=="83" else []
        return dict(count=len(rows), results=rows, next=None)
    def close(self):
        pass


def test_display_collection_uses_reviewed_competition_and_never_invents_score():
    provider = Provider()
    rows = cups.collect(provider, "uefa.ecl", FIXED.date(), FIXED)
    assert len(rows) == 1 and cups.approved(rows[0])
    assert provider.calls[0]["season_id"] == "1606"
    assert rows[0]["score"] is None and rows[0]["display_only"]
    assert rows[0]["status"] == "NOT_STARTED"
    assert rows[0]["date"] == "2026-12-17"
    assert rows[0]["league_id"] == "uefa.ecl"


@pytest.mark.parametrize("patch", [{"season_id":1}, {"league_id":7}, {"home_team_id":43}, {"id":"x"}])
def test_invalid_identity_rejected(patch):
    provider = Provider()
    provider.list_events = lambda **kwargs: dict(count=1, next=None, results=[raw(**patch)])
    with pytest.raises(ValueError):
        cups.collect(provider,"uefa.ecl",FIXED.date(),FIXED)


def test_limit_and_cache(monkeypatch):
    monkeypatch.setattr(cups,"get_settings",lambda:SimpleNamespace(bzzoiro_api_key=True))
    cache = cups.CupDisplayCache(Provider)
    for _ in range(20):
        assert cache.load(FIXED.date(),"uefa.ecl",FIXED)
    assert cache.used == 1
    cache.entries.clear()
    cache.used = cups.BUDGET
    assert cache.load(FIXED.date(),"uefa.ecl",FIXED) is None
    assert cache.used == cups.BUDGET


def test_signed_scope_preferred_and_other_leagues_preserved(monkeypatch):
    monkeypatch.setattr("app.storage.v6610.enabled",lambda:True)
    row = cups.collect(Provider(),"uefa.ecl",FIXED.date(),FIXED)[0]
    class Cache:
        def load(self, today, league, now):
            assert league != "uefa.ecl"
            return []
    original = {"matches":[row,{"id":"domestic","league_id":"en.pl"}]}
    result = cups.extend_report(original,FIXED.date()+timedelta(days=1),FIXED,cache=Cache())
    assert result["matches"] == original["matches"] and result is not original


def test_display_only_fixture_gets_cup_archive_analysis(monkeypatch):
    monkeypatch.setattr("app.storage.v6610.enabled",lambda:True)
    row = cups.collect(Provider(),"uefa.ecl",FIXED.date(),FIXED)[0]
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return FIXED
    monkeypatch.setattr(local_archive,"datetime",FixedClock)
    monkeypatch.setattr(local_archive,"_candidate",lambda:None)
    history = {}
    # Five finished cup matches are enough for a form window; absent technical fields remain absent.
    for i in range(1,6):
        history[str(i)] = dict(league="uefa.ecl",date=(FIXED.date()-timedelta(days=i)).isoformat(),
            home_provider_team_id=42, away_provider_team_id=43, regulation=(2,1),
            observed_at=FIXED-timedelta(days=1), technical_observed_at=None,
            corners=None, first_half_corners=None, yellow_cards=None, red_cards=None)
    monkeypatch.setattr(local_archive,"archive_data",lambda:(history,[],"pin","TEST"))
    monkeypatch.setattr(local_archive,"nearby_fixtures",lambda *_:{"matches":[]})
    monkeypatch.setattr(local_archive,"extend_report",lambda *_:{"matches":[row]})
    result = local_archive.local_archive_match(row["id"], FIXED.date()+timedelta(days=1))
    assert result["analysis"] is None
    assert result["teams"][0]["name"]=="Home"
    # The day path has no V72 pin in production; verified Bzzoiro provider IDs
    # must still receive the identification logo URL (regression: missing logos).
    assert result["teams"][0]["logo_url"]=="https://sports.bzzoiro.com/img/team/42/"
    assert result["teams"][1]["logo_url"]=="https://sports.bzzoiro.com/img/team/43/"
    assert result["teams"][0]["samples"]["all-5"]["form"]["matches"]==5
    assert result["teams"][0]["samples"]["all-5"]["metrics"]["Korner"]["average"] is None
    assert result["analysis_kind"]=="RETROSPECTIVE_STATISTICS_NOT_PREMATCH_PUBLICATION"
    row["provider_season_id"]=1
    with pytest.raises(HTTPException) as exc:
        local_archive.local_archive_match(row["id"], FIXED.date()+timedelta(days=1))
    assert exc.value.status_code==403


# V10.8 feed-scope expansion: licensed Bzzoiro leagues outside the daily
# bulletin join the display/prediction feed through the same identity gates.
FEED_LEAGUES = {"pt.1": ("2", "1310"), "en.3": ("86", "1655"), "en.4": ("87", "1674"),
                "de.2": ("94", "1967"), "sco.1": ("13", "1355"), "gr.1": ("24", "1569")}


class FeedProvider:
    def __init__(self, native, season, *args, **kwargs):
        self.calls = []
        self.native, self.season = native, season
    def list_events(self, **kwargs):
        self.calls.append(kwargs)
        rows = [raw(league_id=int(self.native), season_id=int(self.season))]
        return dict(count=len(rows), results=rows, next=None)
    def close(self):
        pass


@pytest.mark.parametrize("league,native,season",
                         [(lg, n, s) for lg, (n, s) in sorted(FEED_LEAGUES.items())])
def test_v108_feed_leagues_are_reviewed_display_scope(league, native, season):
    from app.archive.versioned_archive import scope
    assert cups.NAMES[league]
    assert scope(league, cups.SEASON) == (native, season)
    provider = FeedProvider(native, season)
    rows = cups.collect(provider, league, FIXED.date(), FIXED)
    assert len(rows) == 1 and cups.approved(rows[0])
    assert provider.calls[0]["league_id"] == native
    assert provider.calls[0]["season_id"] == season
    assert rows[0]["score"] is None and rows[0]["display_only"]


def test_v108_feed_league_identity_mismatch_rejected():
    class WrongLeague(FeedProvider):
        def list_events(self, **kwargs):
            return dict(count=1, next=None, results=[raw(league_id=86, season_id=1655)])
    with pytest.raises(ValueError):
        cups.collect(WrongLeague("2", "1310"), "pt.1", FIXED.date(), FIXED)


def test_daily_target_accepts_approved_feed_league(monkeypatch):
    from app.api import v9_detail
    monkeypatch.setattr("app.storage.v6610.enabled", lambda: True)
    row = cups.collect(FeedProvider("2", "1310"), "pt.1", FIXED.date(), FIXED)[0]
    monkeypatch.setattr(v9_detail, "nearby_fixtures", lambda *_: {"matches": []})
    monkeypatch.setattr(v9_detail, "extend_report", lambda *_: {"matches": [row]})
    target, fixture = v9_detail._daily_target(row["id"], FIXED.date() + timedelta(days=1), FIXED)
    assert target["league"] == "pt.1" and target["date"] == "2026-12-17"
    assert (target["home_provider_team_id"], target["away_provider_team_id"]) == (42, 43)
    assert fixture is row


def test_daily_target_rejects_unapproved_feed_league(monkeypatch):
    from fastapi import HTTPException
    from app.api import v9_detail
    monkeypatch.setattr("app.storage.v6610.enabled", lambda: True)
    row = cups.collect(FeedProvider("2", "1310"), "pt.1", FIXED.date(), FIXED)[0]
    row["provider_season_id"] = "999"
    monkeypatch.setattr(v9_detail, "nearby_fixtures", lambda *_: {"matches": []})
    monkeypatch.setattr(v9_detail, "extend_report", lambda *_: {"matches": [row]})
    with pytest.raises(HTTPException) as exc:
        v9_detail._daily_target(row["id"], FIXED.date() + timedelta(days=1), FIXED)
    assert exc.value.status_code == 403 and exc.value.detail == "BLOCKED_SOURCE_SCOPE"


def test_local_archive_match_rejects_unapproved_feed_league(monkeypatch):
    from fastapi import HTTPException
    monkeypatch.setattr("app.storage.v6610.enabled", lambda: True)
    monkeypatch.setattr(local_archive, "_candidate", lambda: None)
    monkeypatch.setattr(local_archive, "archive_data", lambda: ({}, [], "pin", "TEST"))
    row = cups.collect(FeedProvider("2", "1310"), "pt.1", FIXED.date(), FIXED)[0]
    row["provider_season_id"] = "999"
    monkeypatch.setattr(local_archive, "nearby_fixtures", lambda *_: {"matches": []})
    monkeypatch.setattr(local_archive, "extend_report", lambda *_: {"matches": [row]})
    with pytest.raises(HTTPException) as exc:
        local_archive.local_archive_match(row["id"], FIXED.date() + timedelta(days=1))
    assert exc.value.status_code == 403 and exc.value.detail == "BLOCKED_SOURCE_SCOPE"


def test_tr1_licence_exception_unblocks_daily_coverage(monkeypatch):
    from app.api import daily_prediction
    from app.jobs import v6610_daily
    monkeypatch.setattr("app.storage.v6610.enabled", lambda: True)
    monkeypatch.setattr(v6610_daily, "web_state", lambda: {"days": {}})
    # 2026-27 is covered by the approved Bzzoiro licence exception: the calendar
    # fetches tr.1 live, so the coverage report must not hard-block it.
    report = daily_prediction.nearby_fixtures(FIXED.date(), FIXED)
    assert report["blocked_leagues"] == []
    # 2027-28 has no approved licence and stays explicitly blocked.
    blocked_report = daily_prediction.nearby_fixtures(datetime(2027, 8, 15, tzinfo=cups.IST), FIXED)
    assert blocked_report["blocked_leagues"] == [{"league_id": "tr.1", "reason": "BLOCKED_SOURCE_LICENSE"}]


def test_display_budget_covers_all_scoped_leagues():
    # 15 NAMES leagues x 4 TTL cycles = 60 baseline reads/day; the budget must
    # exceed baseline plus retry headroom or late-cycle leagues starve
    # (regression: SOURCE_UNAVAILABLE coverage gaps).
    assert cups.BUDGET >= 4 * len(cups.NAMES) + 40


def test_display_contract_redacts_provider_identity_and_never_enables_other_routes():
    row = cups.collect(Provider(),"uefa.ecl",FIXED.date(),FIXED)[0]
    result = public_views.display("fixtures/daily",{"matches":[row]})
    safe = result["matches"][0]
    assert safe["display_only"] is True and safe["id"]==row["id"]
    assert "source_match_id" not in safe and "home_provider_team_id" not in safe
    assert "provider_season_id" not in safe
    assert all(not x["calendar_complete"] for x in result["league_coverage"])
    assert public_views.display("local-archive/"+row["id"],{"teams":[],"analysis":None})["analysis"] is None
