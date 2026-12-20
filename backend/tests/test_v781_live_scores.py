from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid5
import pytest
from app.api import v781_live_scores as live

NOW=datetime(2026,12,14,19,tzinfo=timezone.utc)
DAY=NOW.astimezone(live.IST).date()
KICK=NOW-timedelta(hours=1)

def fixture(**kw):
    row=dict(id=str(uuid5(NAMESPACE_URL,"ma-analiz/bzzoiro/match/123")),
        source="bzzoiro",source_match_id="123",league_id="en.pl",season="2026-2027",
        provider_season_id=1058,date=DAY.isoformat(),kickoff_time=KICK.isoformat(),
        home_provider_team_id=1,away_provider_team_id=2,status="NOT_STARTED",score=None)
    row.update(kw)
    return row

def payload(**kw):
    row=dict(id=123,league_id=1,season_id=1058,event_date=KICK.isoformat(),
        home_team_id=1,away_team_id=2,status="2nd_half",home_score=0,away_score=1)
    row.update(kw)
    return row

def test_calendar_live_and_logos(monkeypatch):
    from app.api import season_display, public_views
    row=fixture(league_id="tr.1", provider_season_id="1539", calendar_fixture=True,
                home_team="A", away_team="B")
    item=dict(_context=([],[1,2],"11","1539","123"),kickoff=KICK.isoformat(),home="A",away="B")
    monkeypatch.setattr(season_display,"lookup",lambda *_:("tr.1",item))
    ident=live.identity(row,DAY,NOW)
    assert ident and ident[1:3]==("11","1539")
    raw=payload(league_id=11,season_id=1539,away_score=0)
    assert live.observation(row,raw,ident,NOW)["score"]==[0,0]
    assert live.identity(dict(row,home_provider_team_id=3),DAY,NOW) is None
    assert live.identity(dict(row,away_team="C"),DAY,NOW) is None
    safe=public_views.display("fixtures/daily",dict(matches=[row]),calendar_ids={row["id"]})["matches"][0]
    assert safe["home_logo_url"]=="https://sports.bzzoiro.com/img/team/1/"
    assert "source_match_id" not in safe and "home_provider_team_id" not in safe
    assert "home_logo_url" not in public_views.display("fixtures/daily",dict(matches=[row]))["matches"][0]
    monkeypatch.setattr(season_display,"lookup",lambda *_:None)
    assert live.identity(row,DAY,NOW) is None


def test_identity_and_zero_score():
    row=fixture()
    ident=live.identity(row,DAY,NOW)
    assert live.observation(row,payload(),ident,NOW)["score"]==[0,1]
    assert live.observation(row,payload(home_score=None),ident,NOW)["score"] is None
    assert live.observation(row,payload(status="notstarted"),ident,NOW)["score"] is None
    with pytest.raises(ValueError):
        live.observation(row,payload(away_team_id=3),ident,NOW)
    # tr.1 2026-2027 is in archive scope under the approved Bzzoiro licence
    # (issue #201): identity resolves through scope() and a mismatched
    # provider season fails the identity check (None), it does not raise.
    assert live.identity(fixture(league_id="tr.1"),DAY,NOW) is None
    tr = live.identity(fixture(league_id="tr.1", provider_season_id="1539"),DAY,NOW)
    assert tr and tr[1:3] == ("11","1539")
    assert live.identity(fixture(status="FINISHED"),DAY,NOW) is None
    assert live.identity(fixture(kickoff_time=(NOW+timedelta(hours=1)).isoformat()),DAY,NOW) is None

def test_overlay_only_and_cache(monkeypatch):
    monkeypatch.setenv("MA_ANALIZ_LIVE_SCORE_DISPLAY","1")
    monkeypatch.setattr(live,"get_settings",lambda:SimpleNamespace(bzzoiro_api_key=True))
    monkeypatch.setattr(live,"_cache",{})
    monkeypatch.setattr(live,"_budget_day",None)
    monkeypatch.setattr(live,"_used",0)
    monkeypatch.setattr(live,"_blocked",False)
    calls=[]
    def factory(**kwargs):
        assert not kwargs["cache_enabled"]
        return SimpleNamespace(get_event=lambda mid:(calls.append(mid) or payload()),close=lambda:None)
    report={"matches":[fixture()]}
    result=live.refresh(report,DAY,NOW,provider_factory=factory)
    assert result["matches"][0]["score"]==[0,1]
    assert result["matches"][0]["live_score_status"]=="OBSERVED"
    assert report["matches"][0]["score"] is None
    assert live.refresh(report,DAY,NOW,provider_factory=factory)["matches"][0]["score"]==[0,1]
    assert calls==["123"]
    monkeypatch.setenv("MA_ANALIZ_LIVE_SCORE_DISPLAY","0")
    assert live.refresh(report,DAY,NOW,provider_factory=factory) is report
