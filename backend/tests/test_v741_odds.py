from datetime import datetime, timedelta, timezone
from hashlib import sha256
from uuid import NAMESPACE_URL, uuid5
import json

import httpx
import pytest

from app.jobs import v741_odds_daily as daily
from app.jobs.v6610_daily import checkpoint, Quota, read_file, exclusive
from app.storage import v741_odds as ar
from app.storage.r2 import InMemoryObjectStore
from app.api.v741_odds_view import view

NOW=datetime(2030,1,1,12,tzinfo=timezone.utc)
KICK=NOW+timedelta(hours=3)
HEADERS={"RateLimit-Policy":'"football";q=7500;w=86400',
         "RateLimit":'"football";r=7000;t=43200'}
NATIVE="10"


def fixture(kick=KICK):
    return dict(id=str(uuid5(NAMESPACE_URL,"ma-analiz/bzzoiro/match/"+NATIVE)),
                source="bzzoiro",source_match_id=NATIVE,league_id="it.1",
                home_provider_team_id=62,away_provider_team_id=63,
                kickoff_time=kick.isoformat(),date=kick.astimezone(ar.IST).date().isoformat(),
                source_observed_at=NOW.isoformat(),status="SCHEDULED",score=None)


def payload(at=NOW):
    return {"event_id":10,"last_update_at":at.isoformat(),
            "odds":{"home_win":2.0,"draw":3.5,"away_win":4.0,"over_25_goals":1.9}}


def event(kick=KICK):
    return {"id":10,"league_id":4,"home_team_id":62,"away_team_id":63,
            "event_date":kick.isoformat(),"status":"upcoming"}


def setup(root):
    f=fixture()
    checkpoint(root/"state.json",{"days":{f["date"]:[f]}})
    return f


def factory(handler):
    return lambda **kw:httpx.Client(transport=httpx.MockTransport(handler),**kw)


def test_cadence_and_cutoff():
    for minutes,expected in [(3000,None),(1500,360),(1440,120),(360,30),(60,10),(1,10),(0,None),(-1,None)]:
        v=daily.interval(NOW+timedelta(minutes=minutes),NOW)
        assert v == (timedelta(minutes=expected) if expected is not None else None)


def test_shared_quota_and_archive_readback(tmp_path):
    f=setup(tmp_path)
    shared=Quota(tmp_path,6500,now=lambda:NOW)
    shared.reserve(httpx.Request("GET","https://sports.bzzoiro.com/api/v2/events/"))
    calls=[]
    def handler(req):
        calls.append(req.url.path)
        assert shared.status()["requests"]==1+len(calls)
        assert req.method=="GET"
        return httpx.Response(200,headers=HEADERS,json=payload() if req.url.path.endswith("/odds/") else event())
    kwargs=dict(now_fn=lambda:NOW,client_factory=factory(handler),max_events=1)
    dry=daily.tick(tmp_path,**kwargs)
    assert dry["selected"]==1 and dry["requests"]==0 and not calls
    result=daily.tick(tmp_path,execute=True,token="test",confirmed_remaining=7359,**kwargs)
    assert result["status"]=="LOCAL_OK" and result["requests"]==2 and result["archived"]==1
    assert shared.status()["requests"]==3 and result["production_writes"]==0
    assert len(calls)==2
    assert daily.tick(tmp_path,**kwargs)["selected"]==0
    folder=tmp_path/"odds-v741"/"outbox"
    pin=result["day_pins"][f["date"]]
    plan=json.loads((folder/(pin+".plan.json")).read_bytes())
    store=InMemoryObjectStore()
    for entry in plan:
        raw=(folder/entry["key"]).read_bytes()
        assert sha256(raw).hexdigest()==entry["sha256"]
        store.put_object_if_absent(entry["key"],raw,content_type="application/json")
    shown=view(f,now=NOW,pins={f["date"]:pin},read=store.get_object_bounded)
    assert shown["status"]=="AVAILABLE"
    assert shown["observations"][0]["odds"]["home_win"]==2
    assert shown["observations"][0]["odds"]["under_25_goals"] is None
    assert "event_sha256" not in shown["observations"][0]
    assert view(f,pins={})["status"]=="NOT_CONFIGURED"
    assert view({**f,"status":"POSTPONED"},pins={f["date"]:pin})["status"]=="FIXTURE_UNAVAILABLE"
    assert view(f,now=NOW,pins={f["date"]:"0"*64},read=store.get_object_bounded)["status"]=="ARCHIVE_UNAVAILABLE"
    assert view({**f,"kickoff_time":(KICK+timedelta(minutes=10)).isoformat()},now=NOW,pins={f["date"]:pin},read=store.get_object_bounded)["status"]=="ARCHIVE_UNAVAILABLE"


def test_429_shared_block_and_no_retry(tmp_path):
    setup(tmp_path)
    calls=[]
    def handler(req):
        calls.append(req)
        return httpx.Response(429)
    kw=dict(execute=True,token="test",confirmed_remaining=7000,now_fn=lambda:NOW,client_factory=factory(handler))
    result=daily.tick(tmp_path,**kw)
    assert result["status"]=="STOPPED" and result["requests"]==1
    assert result["shared"]["blocked"] is True and len(calls)==1
    assert daily.tick(tmp_path,**kw)["requests"]==0


def test_low_quota_and_identity_mismatch_stop_before_odds(tmp_path):
    setup(tmp_path)
    calls=[]
    def handler(req):
        calls.append(req)
        return httpx.Response(200,headers={**HEADERS,"RateLimit":'"football";r=1499;t=43200'},json=event())
    result=daily.tick(tmp_path,execute=True,token="test",confirmed_remaining=7000,now_fn=lambda:NOW,client_factory=factory(handler))
    assert result["status"]=="STOPPED" and result["requests"]==1 and result["archived"]==0
    assert len(calls)==1


def test_quota_capacity_and_stale_fixtures(tmp_path):
    f=setup(tmp_path)
    checkpoint(tmp_path/"quota.json",dict(day=NOW.date().isoformat(),requests=5999,by_host={},blocked=False))
    assert daily.tick(tmp_path,now_fn=lambda:NOW)["selected"]==0
    assert daily.due({"days":{f["date"]:[{**f,"source_observed_at":(NOW-timedelta(hours=25)).isoformat()}]}},{},NOW)==[]
    assert daily.due({"days":{f["date"]:[{**f,"status":"FINISHED"}]}},{},NOW)==[]
    with exclusive(tmp_path):
        with pytest.raises(Exception):
            daily.tick(tmp_path,now_fn=lambda:NOW)


def test_content_hash_idempotence_and_missing_odds(tmp_path):
    i=ar.identity(fixture())
    row=ar.observation(i,payload(),NOW,"a"*64,"b"*64)
    pin,plan=ar.stage_day(tmp_path,i["day"],[(i,[row])],NOW)
    assert ar.stage_day(tmp_path,i["day"],[(i,[row])],NOW)==(pin,plan)
    raw=(tmp_path/plan[0]["key"]).read_bytes()
    assert ar.decode_match(raw,plan[0]["sha256"],i,NOW)==[row]
    with pytest.raises(ValueError):
        ar.decode_match(raw+b" ",plan[0]["sha256"],i,NOW)
    with pytest.raises(ValueError):
        ar.encode_match(i,[row,row],NOW)
    with pytest.raises(ValueError):
        ar.observation(i,payload(),KICK,"a"*64,"b"*64)
    with pytest.raises(ValueError):
        ar.encode_match(i,[row,{**row,"observed_at":(NOW+timedelta(minutes=1)).isoformat(),"odds":{**row["odds"],"home_win":2.2}}],NOW+timedelta(minutes=1))


def test_v110_odds_scope_matches_registry():
    # V110 expansion (account-holder approval 2027-01-01/02): every V110 league
    # added to the odds map must carry the archive registry's native id, or its
    # matches never enter the odds queue. tr.2 stays out exactly like tr.1 until
    # the Turkish source scope review completes - never guessed into scope.
    from app.archive.bzzoiro_reader import BZZOIRO_ARCHIVE_LEAGUE_IDS
    added = {"at.1","cz.1","dk.1","fi.1","pl.1","ro.1","sk.1","se.1",
             "ch.1","no.1","bg.1","it.2","fr.2","nl.2","pt.2","es.2","sco.2"}
    assert "tr.2" not in ar.LEAGUES and "tr.1" not in ar.LEAGUES
    for league in added:
        assert ar.LEAGUES.get(league) == int(BZZOIRO_ARCHIVE_LEAGUE_IDS[league]), league
    # The original nine leagues keep their native ids.
    assert ar.LEAGUES["en.pl"] == 1 and ar.LEAGUES["it.1"] == 4 and ar.LEAGUES["uefa.ecl"] == 83
