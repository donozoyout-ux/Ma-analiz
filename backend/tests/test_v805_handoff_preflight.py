from copy import deepcopy
from datetime import datetime, timezone
import pytest

from app.jobs import v6610_daily as worker
from app.jobs.v805_handoff_preflight import inspect_handoff

NOW=datetime(2026,12,15,12,tzinfo=timezone.utc)
DAY=NOW.date().isoformat()


def test_preflight_report_and_no_mutation(tmp_path):
    base=dict(days={},predictions={},settlements={},usage={})
    worker.checkpoint(tmp_path/"state.json",base)
    worker.checkpoint(tmp_path/"quota.json",dict(day=DAY,requests=17,blocked=False))
    before={p.name:p.read_bytes() for p in tmp_path.iterdir()}
    report=inspect_handoff(tmp_path,base,42,NOW,100)
    assert report["local_reserved"]==17
    assert report["signed_version"]==42
    assert report["activation_ready"] is False
    assert report["production_r2_put"]=="NOT_RUN"
    assert report["illustrative_96_state_revisions_per_day_bytes"]==report["state_bytes"]*2880
    assert all((tmp_path/k).read_bytes()==v for k,v in before.items())
    with pytest.raises(ValueError,match="SIGNED_RELEASE_REQUIRED"):
        inspect_handoff(tmp_path,base,0,NOW,100)
    worker.checkpoint(tmp_path/"quota.json",dict(day="2026-12-14",requests=17,blocked=False))
    with pytest.raises(ValueError,match="CURRENT_UTC_QUOTA_REQUIRED"):
        inspect_handoff(tmp_path,base,42,NOW,100)


def test_preflight_rejects_missing_frozen_record(tmp_path):
    base=dict(days={},predictions={"m":{"sha256":"frozen"}},settlements={},usage={})
    local=deepcopy(base)
    local["predictions"].clear()
    worker.checkpoint(tmp_path/"state.json",local)
    worker.checkpoint(tmp_path/"quota.json",dict(day=DAY,requests=17,blocked=False))
    with pytest.raises(ValueError,match="FROZEN_RECORD_CHANGED"):
        inspect_handoff(tmp_path,base,42,NOW,100)
