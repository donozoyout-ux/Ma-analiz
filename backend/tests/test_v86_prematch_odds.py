from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from app.api import prematch_odds as odds, public_views
from app.api.cup_fixture_display import match_id

NOW = datetime(2026,12,16,19,tzinfo=timezone.utc)
KICK = NOW+timedelta(days=1)
DAY = KICK.astimezone(odds.IST).date()


def fixture(**updates):
    return {**dict(id=match_id("123"), league_id="uefa.ecl", season="2026-2027", source="bzzoiro",
                   provider_season_id=1606, source_match_id="123", home_provider_team_id=11,
                   away_provider_team_id=13, score=None, kickoff_time=KICK.isoformat(),
                   date=DAY.isoformat(), status="NOT_STARTED", display_only=True), **updates}


def payload(**updates):
    return {**dict(event_id=123, odds={"home_win":1.9,"draw":3.4,"away_win":4.2},
                   last_update_at=(NOW-timedelta(minutes=5)).isoformat()), **updates}


def test_identity_and_time():
    assert odds.fixture_key(fixture(),DAY,NOW) == (123,KICK,11,13,"83","1606")
    assert odds.fixture_key(fixture(),DAY,KICK) is None
    for patch in [{"source_match_id":"234"},{"id":"broken"},{"score":[0,0]},{"status":"LIVE"},
                  {"live_score_observed_at":NOW.isoformat()},{"status":"POSTPONED"},
                  {"provider_season_id":1200},{"away_provider_team_id":11},{"schedule_conflict":True},
                  {"league_id":"tr.1"},{"source":"unknown"},{"kickoff_time":"not-a-stamp"}]:
        assert odds.fixture_key(fixture(**patch),DAY,NOW) is None


def test_real_decimal_shape_and_clock():
    key = odds.fixture_key(fixture(),DAY,NOW)
    expiry, summ = odds.observation(payload(),key,NOW)
    assert summ["first"] == summ["latest"] and summ["observations"] == 1
    assert expiry == NOW+timedelta(hours=1)
    assert summ["latest"]["odds"]["home_win"] == 1.9
    assert summ["latest"]["odds"]["btts_yes"] is None
    for patch in [{"event_id":124},{"odds":{"home_win":0}},{"odds":{"home_win":True}},
                  {"odds":{"home_win":float("inf")}},{"odds":{}},
                  {"last_update_at":(NOW-timedelta(hours=10)).isoformat()},
                  {"last_update_at":(NOW+timedelta(seconds=1)).isoformat()}]:
        with pytest.raises(ValueError):
            odds.observation(payload(**patch),key,NOW)
    with pytest.raises(ValueError):
        odds.observation(payload(),key,KICK)


def test_loader_deduplication_and_archive_precedence(monkeypatch):
    monkeypatch.setattr(odds,"Thread",lambda **kw:SimpleNamespace(start=lambda:None))
    cache = odds.DisplayOdds()
    row = fixture()
    pinned = {row["id"]:{"verified":True}}
    assert cache.view(DAY,[row],NOW,pinned) == (pinned,"IDLE")
    assert cache.view(DAY,[row,row],NOW,{}) == ({},"IDLE")
    for _ in range(15):
        assert cache.view(DAY,[row],NOW,{}) == ({},"LOADING")
    assert len(cache.pending)==1
    key = cache.take(NOW)
    assert key[0]==123 and cache.used==1
    assert cache.view(DAY,[row],NOW,{}) == ({},"LOADING")
    assert not cache.pending
    cache.cache[key] = odds.observation(payload(),key,NOW)
    cache.current = None
    assert cache.take(NOW) is None
    data, state = cache.view(DAY,[row],NOW,{})
    assert state=="IDLE" and data[row["id"]]["latest"]["odds"]["draw"]==3.4
    assert cache.view(DAY,[row],NOW,pinned)==(pinned,"IDLE")
    assert "odds_summary" not in row
    cache.used=odds.DAILY_LIMIT
    assert cache.view(DAY,[row],NOW+timedelta(hours=2),{})==({},"PAUSED")
    assert cache.view(DAY,[row],NOW+timedelta(hours=6),{})==({},"LOADING")
    assert cache.used==0


def test_transport_rejects_rate_limit_and_unauthorized():
    for status in (401,402,403,429):
        with httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(status))) as c:
            with pytest.raises(odds.Pause):
                odds.request(c,123)
    headers={"RateLimit-Policy":'"football";q=7500;w=86400',"RateLimit":'"football";r=6600;t=5000'}
    def serve(req):
        assert req.method=="GET" and str(req.url)=="https://sports.bzzoiro.com/api/v2/events/123/odds/"
        return httpx.Response(200,json=payload(),headers=headers)
    with httpx.Client(transport=httpx.MockTransport(serve)) as c:
        assert odds.request(c,123)==payload()
        headers["RateLimit"]='"football";r=1500;t=5000'
        with pytest.raises(odds.Pause):
            odds.request(c,123)


def test_public_projection():
    key = odds.fixture_key(fixture(),DAY,NOW)
    _, s = odds.observation(payload(),key,NOW)
    row = fixture(odds_summary=s)
    body = public_views.display("fixtures/daily",dict(matches=[row],odds_status="NO_PIN",odds_refresh="IDLE"))
    assert body["odds_refresh"]=="IDLE" and body["odds_status"]=="NO_PIN"
    assert "source_match_id" not in body["matches"][0]
    assert body["matches"][0]["odds_summary"]["latest"]["odds"]["home_win"]==1.9
    assert "odds_summary" not in public_views.display("fixtures/daily",dict(matches=[row]))["matches"][0]
