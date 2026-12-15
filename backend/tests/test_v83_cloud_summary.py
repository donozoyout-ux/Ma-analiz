from datetime import datetime,timezone
import json
import httpx
import pytest
from app.notifications import v83_cloud_summary as cloud

DAY="2026-12-15"

def body():
    return dict(status="EXPERIMENTAL",storage="R2_VERIFIED",publishable=False,count=1,
      predictions=[dict(match_id="m",day=DAY,experimental=True,publishable=False,data_sha256="a"*64,
        created_at="2026-12-15T11:00:00+00:00",kickoff="2026-12-15T12:00:00+00:00",
        evaluation={m:dict(status="pending",verified=False) for m in cloud.MARKETS})])

def test_aggregate_scope_and_verified_denominator():
    b=body()
    b["predictions"][0]["evaluation"]["1X2"]=dict(status="correct",verified=True)
    c=cloud.aggregate(b,DAY)
    assert c==dict(matches=1,correct=1,incorrect=0,pending=5,insufficient=0)
    assert "%100.00 (n=1)" in cloud.summary(c,DAY)
    b["predictions"][0]["evaluation"]["1X2"]["verified"]=False
    with pytest.raises(ValueError,match="UNVERIFIED"):
        cloud.aggregate(b,DAY)
    b=body()
    b["storage"]="ISOLATED_VOLATILE"
    with pytest.raises(ValueError,match="VERIFIED_API"):
        cloud.aggregate(b,DAY)

def test_receipts_create_only_and_restart_safe():
    objects={}
    sent=[]
    def handler(req):
        if req.url.host=="api.github.com":
            path=req.url.path
            if req.method=="GET":
                return httpx.Response(200 if path in objects else 404,json={})
            payload=json.loads(req.content)
            assert "sha" not in payload and payload["branch"]==cloud.BRANCH
            if path in objects:
                return httpx.Response(422,json={})
            objects[path]=payload
            return httpx.Response(201,json={})
        if req.url.path.endswith("getChat"):
            return httpx.Response(200,json={"ok":True,"result":{"id":-123,"type":"group"}})
        sent.append(json.loads(req.content))
        return httpx.Response(200,json={"ok":True,"result":{"chat":{"id":-123},"message_id":1}})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        c=cloud.aggregate(body(),DAY)
        assert cloud.deliver(client,cloud.GitHubReceipts(client,"fake"),"123:test","-123",DAY,c)=="SENT"
        assert cloud.deliver(client,cloud.GitHubReceipts(client,"fake"),"123:test","-123",DAY,c)=="DEDUPED_OR_UNCERTAIN"
        assert len(objects)==2 and len(sent)==1
        assert "Maç: 1" in sent[0]["text"]
        assert "test" not in str(objects) and "-123" not in str(objects)

def test_no_records_no_delivery():
    assert cloud.deliver(None,None,None,None,DAY,dict(matches=0))=="NO_RECORDS"


def test_cloud_istanbul_catchup():
    assert cloud.scheduled_day(datetime(2026,12,15,20,55,tzinfo=timezone.utc))==DAY
    assert cloud.scheduled_day(datetime(2026,12,15,21,10,tzinfo=timezone.utc))==DAY
    assert cloud.scheduled_day(datetime(2026,12,15,23,0,tzinfo=timezone.utc)) is None
    assert cloud.scheduled_day(datetime(2026,12,15,20,54,tzinfo=timezone.utc)) is None
