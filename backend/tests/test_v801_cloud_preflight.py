from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from shutil import copyfile
import pytest
import httpx

from app.jobs import v801_cloud_preflight as cloud
from app.jobs.v6610_daily import Quota


@pytest.fixture
def safe_env(monkeypatch):
    for key in ("DATABASE_URL", "DAILY_ANALYSIS_READ_DATABASE_URL",
                "MA_ANALIZ_INDEX_PRIVATE_KEY", "WORKER_SIGNING_FILE",
                "DAILY_ANALYSIS_APPROVED_PLAN_SHA256", "MA_ANALIZ_WORKER_STATE"):
        monkeypatch.delenv(key, raising=False)
    for k,v in dict(MA_ANALIZ_STORAGE_MODE="r2_only", MA_ANALIZ_R2_READ_ONLY="1",
                    MA_ANALIZ_V6610="1", DAILY_ANALYSIS_PUBLISH_ENABLED="false").items():
        monkeypatch.setenv(k,v)


@pytest.mark.parametrize("key,value", [
    ("DATABASE_URL","not-allowed"), ("DAILY_ANALYSIS_READ_DATABASE_URL","not-allowed"),
    ("WORKER_SIGNING_FILE","not-allowed"), ("MA_ANALIZ_INDEX_PRIVATE_KEY","not-allowed"),
    ("MA_ANALIZ_WORKER_STATE","not-allowed"), ("DAILY_ANALYSIS_PUBLISH_ENABLED","true"),
    ("DAILY_ANALYSIS_APPROVED_PLAN_SHA256","not-allowed"), ("MA_ANALIZ_R2_READ_ONLY","0"),
])
def test_unsafe_configuration_stops_before_read(safe_env,monkeypatch,key,value):
    monkeypatch.setenv(key,value)
    monkeypatch.setattr(cloud,"read_state",lambda:pytest.fail("read attempted"))
    with pytest.raises(PermissionError):
        cloud.preflight()


def test_requires_signed_release(safe_env,monkeypatch):
    monkeypatch.setattr(cloud,"read_state",lambda:({},0))
    with pytest.raises(ValueError,match="SIGNED_RELEASE_NOT_CONFIRMED"):
        cloud.preflight()


def test_cloud_result(safe_env,monkeypatch):
    monkeypatch.setattr(cloud,"read_state",lambda:({"days":{},"predictions":{}},1))
    result=cloud.preflight()
    assert result["r2_writes"]==result["database_writes"]==result["provider_requests"]==0
    assert result["production_r2_put"]=="NOT_RUN"
    assert result["signed_index_version"]==1


def test_quota_handoff_between_runner_directories(tmp_path):
    old,new=tmp_path/"runner1",tmp_path/"runner2"
    old.mkdir();new.mkdir()
    now=datetime(2026,12,15,12,tzinfo=timezone.utc)
    request=httpx.Request("GET","https://sports.bzzoiro.com/api/v2/events/")
    q=Quota(old,2,now=lambda:now)
    q.reserve(request)
    copyfile(old/"quota.json",new/"quota.json")
    q2=Quota(new,2,now=lambda:now)
    assert q2.status()["requests"]==1
    q2.reserve(request)
    q2.observe(SimpleNamespace(status_code=429))
    with pytest.raises(RuntimeError,match="PERSISTENT_QUOTA_EXHAUSTED"):
        Quota(new,2,now=lambda:now).reserve(request)
    assert Quota(new,2,now=lambda:now+timedelta(days=1)).status()["requests"]==0
    (new/"quota.json").write_text('{"payload":{},"sha256":"invalid"}')
    with pytest.raises(ValueError,match="STATE_INTEGRITY"):
        q2.reserve(request)
