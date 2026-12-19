from datetime import datetime, timedelta
import gzip
import io
import json
from hashlib import sha256
from types import SimpleNamespace
import pytest
from app.api import saved_analysis as sa, season_display as sd


def test_isolated_read(monkeypatch):
    day = "2026-12-19"
    data = gzip.compress(json.dumps(dict(day=day, schema=1, items={"u":{}})).encode())
    key = f"v107/analysis/{day}/1234567891234.json.gz"
    c = SimpleNamespace(close=lambda:None)
    def listing(**kwargs):
        assert kwargs["Prefix"] == "v107/analysis/2026-12-19/"
        return {"Contents":[{"Key":key}]}
    c.list_objects_v2 = listing
    digest = sha256(data).hexdigest()
    c.get_object = lambda **kw:dict(Body=io.BytesIO(data), Metadata={"sha256":digest})
    monkeypatch.setattr(sa, "open_client", lambda:c)
    assert sa.load(day) == {"u":{}}
    digest = "wrong"
    with pytest.raises(ValueError, match="integrity"):
        sa.load(day)
    key = "v75/history/1234567891234.json.gz"
    with pytest.raises(ValueError, match="scope"):
        sa.load(day)


def test_calendar_reuses_only_matching_default(monkeypatch):
    now = datetime(2026,12,19,14,tzinfo=sa.IST)
    monkeypatch.setattr(sa,"datetime",type("Clock",(datetime,),{"now":staticmethod(lambda tz:now)}))
    day = str(now.date())
    kickoff = (now+timedelta(hours=1)).isoformat()
    metrics = {k:dict(n=5, own=0) for k in ("corners","yellow","red","half_corners")}
    report = dict(id="a",day=day,cutoff=day,teams=["A","B"],state="READY",metrics=[metrics]*2,
                  sample=[10,10],base=0,technical="IDLE")
    row = dict(at=now.isoformat(),kickoff=kickoff,league="en.2",report=report)
    monkeypatch.setattr(sa,"cached",lambda d:{"a":row})
    item=dict(day=day,home="A",away="B",kickoff=kickoff,status="SCHEDULED",_context=([],[1,2],"12","1111","1"))
    monkeypatch.setattr(sd,"assess",lambda *a: (_ for _ in ()).throw(RuntimeError("computed")))
    assert sd.detail("a","en.2",item,{},True) is report
    with pytest.raises(RuntimeError,match="computed"):
        sd.detail("a","en.2",item,{"size":"5"},True)
    for key,value in [("home","C"),("status","POSTPONED"),("kickoff",now.isoformat())]:
        with pytest.raises(RuntimeError,match="computed"):
            sd.detail("a","en.2",{**item,key:value},{},True)
    assert sa.combine(report,[{"red":dict(n=2)},{}],"LOADING")["metrics"][0]["red"]["own"]==0
    monkeypatch.setattr(sa,"cached",lambda d:1/0)
    assert sa.saved("a",day,"en.2",["A","B"],kickoff,"SCHEDULED") is None
