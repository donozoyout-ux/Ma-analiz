"""Offline tests for staged, create-only transfer and its readback gates."""
from hashlib import sha256
import json

import pytest
from botocore.exceptions import ClientError

from app.jobs import v6_r2_transfer as transfer
from app.storage.r2 import InMemoryObjectStore, R2ObjectStore, parquet_bytes


@pytest.fixture
def inputs():
    bodies = {}
    objects = []
    for n in (1, 2):
        body = parquet_bytes([{"result": n}])
        digest = sha256(body).hexdigest()
        key = f"staging/v6-cc0/season=2024-2025/league=test.{n}/{digest}.parquet"
        bodies[key] = body
        objects.append({"proposed_key": key, "bytes": len(body), "sha256": digest, "rows": 1})
    package = {"cc0_rows": 2, "bytes": sum(map(len, bodies.values())), "partitions": 2, "objects": objects}
    raw = json.dumps(package).encode()
    return transfer.make_plan(package, raw, "test-target"), bodies, raw


def run(store, inputs, phase, events):
    plan, bodies, raw = inputs
    transfer.run_phase(store, plan, bodies, raw, phase=phase, approval=transfer.approval_id(plan, phase),
                       private_confirmed=True, emit=events.append)


def test_pilot_then_remaining_and_replay(inputs):
    store, events = InMemoryObjectStore(), []
    plan, _, _ = inputs
    with pytest.raises(ValueError, match="R2_READBACK_SIZE"):
        run(store, inputs, "remaining", events)
    assert not store.list_objects()
    run(store, inputs, "pilot", events)
    assert [obj.key for obj in store.list_objects()] == [plan["pilot"]["proposed_key"]]
    assert events[0]["status"] == "CREATED"
    run(store, inputs, "pilot", events)
    assert events[1]["status"] == "IDENTICAL_EXISTS"
    run(store, inputs, "remaining", events)
    assert len(store.list_objects()) == 3
    assert events[-1]["key"] == plan["stage_manifest_after_all_readbacks"]
    run(store, inputs, "remaining", events)
    assert len(store.list_objects()) == 3
    assert all(event["status"] == "IDENTICAL_EXISTS" for event in events[-2:])


def test_approval_privacy_and_existing_conflict_fail_closed(inputs):
    store, events = InMemoryObjectStore(), []
    plan, bodies, raw = inputs
    with pytest.raises(ValueError, match="PHASE_APPROVAL_REQUIRED"):
        transfer.run_phase(store, *inputs, phase="pilot", approval=transfer.approval_id(plan, "remaining"),
                           private_confirmed=True)
    with pytest.raises(ValueError, match="PRIVATE_BUCKET_CONFIRMATION_REQUIRED"):
        transfer.run_phase(store, *inputs, phase="pilot", approval=transfer.approval_id(plan, "pilot"))
    assert not store.list_objects()
    pilot = plan["pilot"]["proposed_key"]
    wrong = b"!" + bodies[pilot][1:]
    store.put_object_if_absent(pilot, wrong, content_type=transfer.PARQUET,
                               metadata={"sha256": sha256(bodies[pilot]).hexdigest(), "row-count": "1"})
    with pytest.raises(ValueError, match="R2_READBACK_SHA256"):
        run(store, inputs, "pilot", events)
    assert store.get_object(pilot) == wrong and not events


def test_bad_readback_stops_before_staging_manifest(inputs):
    class BrokenReadback(InMemoryObjectStore):
        bad_key = None

        def get_object_bounded(self, key, limit):
            body = super().get_object_bounded(key, limit)
            return b"!" + body[1:] if key == self.bad_key else body

    store, events = BrokenReadback(), []
    plan, _, _ = inputs
    run(store, inputs, "pilot", events)
    store.bad_key = plan["remaining"][0]["proposed_key"]
    with pytest.raises(ValueError, match="R2_READBACK_SHA256"):
        run(store, inputs, "remaining", events)
    assert not store.head_object(plan["stage_manifest_after_all_readbacks"])


def test_s3_adapter_sends_atomic_condition_and_recognizes_412():
    class FakeClient:
        def put_object(self, **kwargs):
            assert kwargs["IfNoneMatch"] == "*"
            assert kwargs["Bucket"] == "test-bucket"
            raise ClientError({"ResponseMetadata": {"HTTPStatusCode": 412}}, "PutObject")

    store = R2ObjectStore.__new__(R2ObjectStore)
    store.bucket, store.client = "test-bucket", FakeClient()
    with pytest.raises(FileExistsError):
        store.put_object_if_absent("staging/object", b"test", content_type=transfer.PARQUET)



def test_production_reader_defaults_closed_and_pins_manifest(monkeypatch):
    from types import SimpleNamespace
    from fastapi import HTTPException
    from app.api import r2_match_analysis as api
    from app.core.config import Settings

    assert not Settings(_env_file=None).v6_cc0_reader_enabled
    calls = []
    settings = SimpleNamespace(app_env="development", v6_cc0_reader_enabled=False, v6_cc0_manifest_sha256="wrong")
    store = SimpleNamespace(bucket=api.BUCKET, client=SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(api, "get_settings", lambda: settings)
    monkeypatch.setattr(api, "R2ObjectStore", lambda **_: store)
    monkeypatch.setattr(api, "read_snapshot", lambda *args, **kwargs: calls.append(kwargs) or [])
    assert api.load("de.bl1", "2024-2025") == [] and calls == [{}]
    settings.v6_cc0_reader_enabled = True
    with pytest.raises(HTTPException, match="VERIFIED_ARCHIVE_UNAVAILABLE"):
        api.load("de.bl1", "2024-2025")
    assert calls == [{}]
    settings.v6_cc0_manifest_sha256 = transfer.PACKAGE_SHA256
    assert api.load("de.bl1", "2024-2025") == []
    assert calls[-1] == {"cc0_manifest_sha256": transfer.PACKAGE_SHA256}
