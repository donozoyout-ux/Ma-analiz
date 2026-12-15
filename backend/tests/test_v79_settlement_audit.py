from datetime import datetime, timezone
from app.jobs import v79_settlement_audit as a

def test_pending_not_in_accuracy(monkeypatch):
    monkeypatch.setattr(a,"evaluate",lambda *args:{"predictions":1,"records":{"x":{
        "1X2":{"status":"pending","actual":0},
        "BTTS":{"status":"correct","actual":1}}}})
    now=datetime(2026,12,14,22,tzinfo=timezone.utc)
    s={"days":{"2026-12-14":[{"id":"x","status":"FINISHED"}]},
       "predictions":{"x":{"payload":{"league":"it.1","kickoff":"2026-12-14T20:00:00Z"}}}}
    r=a.audit(s,now)
    assert r["market_records"]==2 and r["verified_accuracy"]==1
    assert r["pending_reasons"]=={"SECOND_SOURCE_ADAPTER_REQUIRED":1}
    assert r["r2_writes"]==r["provider_requests"]==0
