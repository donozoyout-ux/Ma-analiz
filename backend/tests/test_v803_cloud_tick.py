from datetime import datetime, timezone
from copy import deepcopy

import httpx
import pytest

from app.jobs import v803_cloud_tick as cloud
from app.jobs import v6610_daily as worker
from app.storage.v801_journal import Journal, DurableQuota
from test_v801_journal import Remote


NOW=datetime(2026,12,15,12,tzinfo=timezone.utc)
DAY=NOW.date().isoformat()


@pytest.fixture
def isolated(monkeypatch):
    monkeypatch.setenv("MA_ANALIZ_STORAGE_MODE","r2_only")
    monkeypatch.setenv("MA_ANALIZ_V6610","1")
    monkeypatch.setenv("MA_ANALIZ_R2_READ_ONLY","1")
    monkeypatch.setenv("BZZOIRO_API_KEY","isolated-test-key")
    monkeypatch.setattr(worker,"clock",lambda:NOW)
    monkeypatch.setattr(worker,"due",lambda now, days, completed, reviews:
                        [] if "test/refresh" in completed else ["test/refresh"])
    worker.get_settings.cache_clear()
    yield
    worker.get_settings.cache_clear()


def seed():
    return dict(days={},predictions={},settlements={},usage=dict(get=0,list=0,put=0,delete=0,bytes=0))


def start(remote,base):
    cloud.bootstrap(remote,base,deepcopy(base),dict(day=DAY,requests=2,blocked=False),
                    day=DAY,limit=5)


def test_actual_tick_restart_and_quota(tmp_path,monkeypatch,isolated):
    remote=Remote()
    base=seed()
    start(remote,base)
    hits=[]
    def handler(request):
        assert DurableQuota(remote,DAY,5).status()["requests"]==3
        hits.append(str(request.url))
        return httpx.Response(200,json={"id":1})
    def refresh(state,provider,second,now,history,save,archive_day,rechecks):
        provider.get_event("1")
        state["observed"]=True
        save()
    monkeypatch.setattr(worker,"refresh",refresh)
    def history():
        pytest.fail("Unexpected archive access")
    transport=httpx.MockTransport(handler)
    result=cloud.isolated_tick(remote,tmp_path/"one",base,"run-1",5,transport,history)
    assert result["status"]=="OK" and result["quota"]["requests"]==3
    result=cloud.isolated_tick(remote,tmp_path/"two",base,"run-2",5,transport,history)
    assert result["status"]=="NOOP" and len(hits)==1
    state=Journal(remote,"state").head()["body"]["payload"]
    assert state["active_run"] is None and state["state"]["observed"] is True
    assert state["state"]["completed"]==["test/refresh"]


def test_crash_keeps_claim_and_reserved_quota(tmp_path,monkeypatch,isolated):
    remote=Remote()
    base=seed()
    start(remote,base)
    def handler(request):
        raise RuntimeError("INTERRUPTED")
    def refresh(state,provider,*args):
        provider.get_event("1")
    monkeypatch.setattr(worker,"refresh",refresh)
    transport=httpx.MockTransport(handler)
    with pytest.raises(RuntimeError,match="INTERRUPTED"):
        cloud.isolated_tick(remote,tmp_path/"one",base,"run-1",5,transport,lambda:None)
    assert DurableQuota(remote,DAY,5).status()["requests"]==3
    with pytest.raises(PermissionError,match="ALREADY_CLAIMED"):
        cloud.isolated_tick(remote,tmp_path/"two",base,"run-2",5,transport,lambda:None)


def test_scope_handoff_and_frozen_records():
    remote=Remote()
    base=seed()
    base["predictions"]["frozen"]={"sha256":"original"}
    changed=deepcopy(base)
    changed["predictions"]["frozen"]={"sha256":"changed"}
    with pytest.raises(ValueError,match="FROZEN"):
        cloud.bootstrap(remote,base,changed,dict(day=DAY,requests=2,blocked=False),day=DAY,limit=5)
    assert not remote.objects
    start(remote,base)
    quota=cloud.CloudQuota(remote,5,now=lambda:NOW)
    with pytest.raises(PermissionError):
        quota.reserve(httpx.Request("POST","https://sports.bzzoiro.com/api/v2/events/"))
    assert quota.status()["requests"]==2
    req=httpx.Request("GET","https://sports.bzzoiro.com/api/v2/events/")
    quota.reserve(req)
    quota.observe(httpx.Response(429,request=req))
    with pytest.raises(RuntimeError,match="QUOTA_EXHAUSTED"):
        quota.reserve(req)


def test_revision_bound_recovery_and_restart(tmp_path,monkeypatch,isolated):
    remote=Remote()
    base=seed()
    start(remote,base)
    def refresh(state,provider,second,now,history,save,archive_day,rechecks):
        provider.get_event("1")
        state["checkpointed"]=True
        save()
        raise RuntimeError("INTERRUPTED_AFTER_SAVE")
    monkeypatch.setattr(worker,"refresh",refresh)
    transport=httpx.MockTransport(lambda request:httpx.Response(200,json={"id":1}))
    with pytest.raises(RuntimeError,match="INTERRUPTED_AFTER_SAVE"):
        cloud.isolated_tick(remote,tmp_path/"one",base,"run-1",5,transport,lambda:None)
    head=Journal(remote,"state").head()
    assert head["body"]["payload"]["state"]["checkpointed"]
    with pytest.raises(PermissionError,match="REVISION_CHANGED"):
        cloud.recover_isolated(remote,base,stopped_run="run-1",expected_sha256="wrong")
    with pytest.raises(PermissionError,match="RUN_MISMATCH"):
        cloud.recover_isolated(remote,base,stopped_run="run-2",expected_sha256=head["sha256"])
    cloud.recover_isolated(remote,base,stopped_run="run-1",expected_sha256=head["sha256"])
    assert DurableQuota(remote,DAY,5).status()["requests"]==3
    def complete(state,provider,*args):
        assert state["checkpointed"] is True
        provider.get_event("2")
    monkeypatch.setattr(worker,"refresh",complete)
    result=cloud.isolated_tick(remote,tmp_path/"two",base,"run-2",5,transport,lambda:None)
    assert result["status"]=="OK" and result["quota"]["requests"]==4
    with pytest.raises(PermissionError,match="REVISION_CHANGED"):
        cloud.recover_isolated(remote,base,stopped_run="run-1",expected_sha256=head["sha256"])
