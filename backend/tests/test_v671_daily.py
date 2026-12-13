from hashlib import sha256
from io import BytesIO

import pytest
from botocore.exceptions import ClientError

from app.analysis.v6610_learning import card_result, evaluate
from app.storage.v671 import BUCKET, transfer, package, key, restore_versions, validate
from test_v6610_pipeline import NOW, state

DAY = "2026-12-12"


class Fake:
    def __init__(self):
        self.files = {}
        self.writes = 0

    def get_object(self, Bucket, Key):
        assert Bucket == BUCKET
        if Key not in self.files:
            raise ClientError(dict(Error=dict(Code="NoSuchKey"),
                                   ResponseMetadata=dict(HTTPStatusCode=404)), "GetObject")
        data = self.files[Key]
        return dict(Body=BytesIO(data), ContentLength=len(data))

    def put_object(self, Bucket, Key, Body, IfNoneMatch, ContentType):
        assert Bucket == BUCKET and IfNoneMatch == "*" and Key not in self.files
        self.files[Key] = Body
        self.writes += 1


def seed():
    return dict(days={}, predictions={}, settlements={}, usage=dict(get=37, bytes=163072))


def revision(folder, score):
    raw = package(dict(days={DAY: [dict(id="m", date=DAY, league_id="de.bl1", score=score)]}), DAY)
    pin = sha256(raw).hexdigest()
    path = folder/key(DAY, pin)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return {DAY: pin}


def test_immutable_revisions_and_diskless_restore(tmp_path):
    remote = Fake()
    for score in (None, [2, 1]):
        pins = revision(tmp_path, score)
        plan = transfer(remote, tmp_path, pins)
        assert plan["missing"] == 1 and plan["writes"] == 0
        with pytest.raises(PermissionError):
            transfer(remote, tmp_path, pins, approved="wrong")
        for n in (1, 0):
            assert transfer(remote, tmp_path, pins, approved=plan["plan_sha256"])["writes"] == n
        assert restore_versions(remote, seed(), pins)["days"][DAY][0]["score"] == score
    assert remote.writes == 2
    remote.files[key(DAY, pins[DAY])] = b"bad"
    with pytest.raises(ValueError, match="REVISION_HASH"):
        transfer(remote, tmp_path, pins, approved=plan["plan_sha256"])
    assert remote.writes == 2


def test_no_unverified_extended_performance():
    data, _, _ = state()
    data["analyses"] = {"m": dict(created_at=data["predictions"]["m"]["payload"]["created_at"],
                                  cards=[dict(key="asian", values=[.8,.2])])}
    result = evaluate(data, NOW, 7)["analysis_markets"]["asian"]
    assert result["matches"] == 0 and result["pending"] == 1 and result["accuracy"] is None


def test_technical_confirmation_and_goal_settlement():
    outcome = dict(score=[2,0], corners=[5,4], source_receipts=[{},{}])
    assert card_result(dict(key="asian"), outcome) == 0
    assert card_result(dict(key="scores", labels=["1–0","Diğer"]), outcome) == 1
    assert card_result(dict(key="corners0"), outcome) is None
    for receipt in outcome["source_receipts"]:
        receipt["corners"] = [5,4]
    assert card_result(dict(key="corners0"), outcome) == 1
    assert card_result(dict(key="corners1"), outcome) == 0


def test_package_scope():
    with pytest.raises(ValueError):
        key(DAY, "../out")
    raw = package(dict(days={DAY: [dict(id="m", date=DAY, league_id="tr.1")]}), DAY)
    with pytest.raises(ValueError, match="ROWS"):
        validate(raw, DAY, sha256(raw).hexdigest())


def test_tick_stages_and_recovers_local_outbox(tmp_path, monkeypatch):
    import sys
    import daily_runtime
    from app.jobs import v6610_daily as job, v671_daily as pipeline
    from app.storage import v6610

    data = seed()
    data["usage"].update(list=1, put=0, delete=0)
    data["days"][DAY] = [dict(id="m", league_id="de.bl1", date=DAY, score=[2, 1],
                              status="FINISHED", referee="Test", corners=[3, 4])]
    data["completed"] = ["2026-12-13/bulletin"]
    monkeypatch.setattr(v6610, "batch", lambda: data)
    monkeypatch.setattr(pipeline, "clock", lambda: NOW)
    monkeypatch.setattr(job, "clock", lambda: NOW)
    monkeypatch.setattr(job, "due", lambda *args: [])
    monkeypatch.setattr(sys, "argv", ["daily_runtime", "tick", "--state", str(tmp_path)])
    for name in ("MA_ANALIZ_WEB_READ_ONLY", "MA_ANALIZ_STORAGE_MODE", "MA_ANALIZ_V6610",
                 "MA_ANALIZ_WORKER_STATE", "DATABASE_URL"):
        monkeypatch.setenv(name, "")
    job.checkpoint(tmp_path/"state.json", data)
    daily_runtime.main()
    pins = job.read_file(tmp_path/"pins.json")
    daily_runtime.main()
    assert job.read_file(tmp_path/"pins.json") == pins
    remote = Fake()
    plan = transfer(remote, tmp_path/"outbox", pins)
    transfer(remote, tmp_path/"outbox", pins, approved=plan["plan_sha256"])
    assert restore_versions(remote, seed(), pins)["days"] == data["days"]
    job.get_settings.cache_clear()
