from datetime import timedelta
import json
import httpx
import pytest
from test_v741_odds import NOW,KICK,HEADERS,fixture,payload,event,setup,factory
from app.jobs import v741_odds_daily as daily
from app.jobs.v6610_daily import Quota,read_file,checkpoint
from app.jobs.v742_odds_transfer import prepare,transfer,plan_hash
from app.storage import v741_odds as ar,v742_odds_summary as summary
from app.storage.r2 import InMemoryObjectStore
from app.api.v742_odds_list import view
from app.api.public_views import display,allowed,IST
from datetime import datetime
from starlette.datastructures import QueryParams


def test_auto_probe_and_daily_stop(tmp_path):
    f=setup(tmp_path)
    calls=[]
    def handler(req):
        calls.append(req.url.path)
        return httpx.Response(200,headers={**HEADERS,"RateLimit":'"football";r=1499;t=43200'},json=event())
    kw=dict(execute=True,automatic=True,token="test",now_fn=lambda:NOW,client_factory=factory(handler))
    res=daily.tick(tmp_path,**kw)
    assert res["requests"]==1 and res["status"]=="STOPPED"
    assert read_file(tmp_path/"odds-v741"/(NOW.date().isoformat()+"-provider.json"))["blocked"] is True
    assert daily.tick(tmp_path,**{**kw,"now_fn":lambda:NOW+timedelta(minutes=31)})["requests"]==0
    assert len(calls)==1


def test_auto_receipt_and_shared_worker_budget(tmp_path):
    setup(tmp_path)
    calls=[]
    def handler(req):
        calls.append(req.url.path)
        return httpx.Response(200,headers={**HEADERS,"RateLimit":'"football";r=1502;t=43200'},json=payload() if req.url.path.endswith("/odds/") else event())
    kw=dict(execute=True,automatic=True,token="test",now_fn=lambda:NOW,client_factory=factory(handler))
    res=daily.tick(tmp_path,**kw)
    assert res["archived"]==1 and res["requests"]==2 and res["summary_pins"]
    q=Quota(tmp_path,6500,now=lambda:NOW)
    q.reserve(httpx.Request("GET","https://sports.bzzoiro.com/api/v2/events/"))
    assert daily.tick(tmp_path,**{**kw,"now_fn":lambda:NOW+timedelta(minutes=31)})["requests"]==0
    assert len(calls)==2


def test_rehearsal_and_summary_scope(tmp_path):
    f=fixture()
    i=ar.identity(f)
    later=NOW+timedelta(minutes=1)
    rows=[ar.observation(i,payload(),NOW,"a"*64,"b"*64),
          ar.observation(i,{**payload(later),"odds":{**payload()["odds"],"home_win":1.8}},later,"c"*64,"d"*64)]
    hp,_=ar.stage_day(tmp_path,i["day"],[(i,rows)],later)
    plan,objects=prepare(tmp_path,{i["day"]:hp},later)
    assert len(objects)==3
    store=InMemoryObjectStore()
    assert transfer(store,plan,objects,target="isolated")["writes"]==0
    with pytest.raises(PermissionError):
        transfer(store,plan,objects,target="isolated",approved="0"*64)
    approval=plan_hash(plan,"isolated")
    assert transfer(store,plan,objects,target="isolated",approved=approval)["writes"]==3
    assert transfer(store,plan,objects,target="isolated",approved=approval)["writes"]==0
    seen=[]
    def read(key,limit):
        seen.append(key)
        return store.get_object_bounded(key,limit)
    kw=dict(pins=plan["summary_pins"],history_pins=plan["history_pins"],read=read,now=later)
    status,result=view(i["day"],[f,{**f,"id":"unmatched"}],**kw)
    assert status=="AVAILABLE" and len(seen)==1 and set(result)=={f["id"]}
    s=result[f["id"]]
    assert s["distinct_polls"]==2 and s["first"]["odds"]["home_win"]==2 and s["latest"]["odds"]["home_win"]==1.8
    assert "identity" not in s and "odds_sha256" not in s["latest"]
    assert view(i["day"],[{**f,"status":"POSTPONED"}],**kw)[1]=={}
    assert view(i["day"],[{**f,"kickoff_time":(KICK+timedelta(minutes=1)).isoformat()}],**kw)[1]=={}
    assert view(i["day"],[f],**{**kw,"history_pins":{i["day"]:"0"*64}})[0]=="ARCHIVE_UNAVAILABLE"
    body=display("fixtures/daily",{"odds_status":status,"matches":[{**f,"odds_summary":s}]})
    assert body["matches"][0]["odds_summary"]["latest"]["odds"]["home_win"]==1.8
    assert "source_match_id" not in body["matches"][0]
    assert "identity" not in body["matches"][0]["odds_summary"]
    # Existing conflicting object aborts before any missing object is created.
    other=InMemoryObjectStore()
    key=plan["objects"][-1]["key"]
    other.put_object_if_absent(key,b"x",content_type="application/json")
    with pytest.raises(ValueError):
        transfer(other,plan,objects,target="isolated",approved=approval)
    assert len(other.list_objects())==1


def test_day_scope():
    today=datetime.now(IST).date()
    for d in [today,today+timedelta(days=1)]:
        assert allowed("fixtures/daily",QueryParams({"day":d.isoformat(),"odds":"true"}))
    assert not allowed("fixtures/daily",QueryParams({"day":(today+timedelta(days=2)).isoformat(),"odds":"true"}))
    assert not allowed("fixtures/daily",QueryParams({"day":today.isoformat(),"odds":"false"}))
