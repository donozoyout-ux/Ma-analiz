from datetime import datetime,timezone
import json
import httpx
import pytest
from app.notifications import v82_worker as worker

NOW=datetime(2026,12,15,20,55,tzinfo=timezone.utc)
DAY="2026-12-15"

def test_schedule_istanbul_and_catchup():
    assert worker.due_summary(NOW)==DAY
    assert worker.due_summary(datetime(2026,12,15,21,15,tzinfo=timezone.utc))==DAY
    assert worker.due_summary(datetime(2026,12,15,17,0,tzinfo=timezone.utc)) is None

def test_summary_sent_once_and_coupon_blocked(tmp_path,monkeypatch):
    monkeypatch.setattr(worker,"daily_coupon",lambda *args:{"example":"private"})
    monkeypatch.setattr(worker,"daily_summary",lambda *args:"Verified aggregate report")
    sent=[]
    def handler(req):
        if req.url.path.endswith("getChat"):
            return httpx.Response(200,json={"ok":True,"result":{"id":-123,"type":"supergroup"}})
        sent.append(json.loads(req.content))
        return httpx.Response(200,json={"ok":True,"result":{"chat":{"id":-123},"message_id":1}})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        kw=dict(client=client,token="123:test",chat="-123")
        assert worker.tick({},1,NOW,worker.LocalReceipts(tmp_path),**kw)["summary"]=="PREVIEW_ONLY"
        assert not sent
        report=worker.tick({},1,NOW,worker.LocalReceipts(tmp_path),send=True,**kw)
        assert report["summary"]=="SENT"
        assert report["coupon_delivery"]=="BLOCKED_NON_PUBLISHABLE"
        assert worker.tick({},1,NOW,worker.LocalReceipts(tmp_path),send=True,**kw)["summary"]=="DEDUPED_OR_UNCERTAIN"
        assert len(sent)==1
        with pytest.raises(ValueError,match="SIGNED_RELEASE_REQUIRED"):
            worker.tick({},0,NOW,worker.LocalReceipts(tmp_path),send=True,**kw)

def test_uncertain_delivery_is_not_retried(tmp_path,monkeypatch):
    monkeypatch.setattr(worker,"daily_coupon",lambda *args:None)
    monkeypatch.setattr(worker,"daily_summary",lambda *args:"Summary")
    sends=[]
    def handler(req):
        if req.url.path.endswith("getChat"):
            return httpx.Response(200,json={"ok":True,"result":{"id":-123,"type":"supergroup"}})
        sends.append(1)
        raise httpx.ReadTimeout("simulated")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        kw=dict(client=client,token="123:test",chat="-123",send=True)
        assert worker.tick({},1,NOW,worker.LocalReceipts(tmp_path),**kw)["summary"]=="UNCERTAIN"
        assert worker.tick({},1,NOW,worker.LocalReceipts(tmp_path),**kw)["summary"]=="DEDUPED_OR_UNCERTAIN"
    assert len(sends)==1
