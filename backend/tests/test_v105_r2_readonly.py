from datetime import datetime, timezone

import pytest

from app.storage import v105_r2_readonly as ro
from app.storage.r2 import InMemoryObjectStore

RECORD = {
    "id": "coupon-1", "user_id": "user-1", "kind": "BALANCED", "status": "OPEN",
    "stake": "50.00", "total_odds": "3.6000", "payout": None,
    "created_at": "2026-12-19T12:00:00+00:00", "settled_at": None,
    "virtual": True, "real_money": False, "legs": [],
}


def test_readonly_view_blocks_every_mutating_operation():
    store = InMemoryObjectStore()
    view = ro.readonly_view(store)
    for name, args in (("put_object", ("k", b"")),
                       ("put_object_if_absent", ("k", b"")),
                       ("put_parquet", ("k", [])),
                       ("delete_object", ("k",))):
        with pytest.raises(PermissionError, match="R2_PRODUCTION_WRITE_FORBIDDEN"):
            getattr(view, name)(*args)
    # Reads still work through the same facade.
    store.put_object("k", b"body", content_type="text/plain")
    assert view.get_object("k") == b"body"
    assert view.object_exists("k") is True
    assert view.head_object("k").size == 4


def test_history_key_validation():
    assert ro.history_key("coupon-1", "2026-12-19") == "v105/coupon-history/2026-12-19/coupon-1.json"
    with pytest.raises(ValueError, match="COUPON_ID_REQUIRED"):
        ro.history_key("", "2026-12-19")
    with pytest.raises(ValueError, match="HISTORY_DAY_REQUIRED"):
        ro.history_key("coupon-1", "2026-12-199")
    with pytest.raises(ValueError, match="HISTORY_DAY_REQUIRED"):
        ro.history_key("coupon-1", "2026-02-30")


def test_rehearsal_write_readback_and_immutability():
    store = InMemoryObjectStore()
    receipt = ro.rehearse_history_snapshot(store, RECORD)
    assert receipt["status"] == "CREATED"
    record = ro.read_history(store, receipt["key"])
    assert record["payload"]["id"] == "coupon-1"
    assert record["publishable"] is False and record["virtual"] is True
    again = ro.rehearse_history_snapshot(store, RECORD)
    assert again["status"] == "UNCHANGED"
    assert ro.list_history(store, day="2026-12-19")[0]["payload"]["id"] == "coupon-1"


def test_rehearsal_refuses_production_stores_and_non_virtual_records():
    class FakeProductionStore:
        def put_object_if_absent(self, *args, **kwargs):
            raise AssertionError("production write attempted")

    with pytest.raises(PermissionError, match="ISOLATED_REHEARSAL_ONLY"):
        ro.rehearse_history_snapshot(FakeProductionStore(), RECORD)
    store = InMemoryObjectStore()
    with pytest.raises(ValueError, match="VIRTUAL_RECORD_REQUIRED"):
        ro.rehearse_history_snapshot(store, {**RECORD, "real_money": True})
    with pytest.raises(ValueError, match="VIRTUAL_RECORD_REQUIRED"):
        ro.rehearse_history_snapshot(store, {**RECORD, "virtual": False})


def test_corrupted_object_fails_closed():
    store = InMemoryObjectStore()
    receipt = ro.rehearse_history_snapshot(store, RECORD)
    store.put_object(receipt["key"], b"{corrupted", content_type="application/json")
    with pytest.raises(ValueError):
        ro.read_history(store, receipt["key"])


def test_integration_plan_declares_read_only_boundary():
    plan = ro.integration_plan()
    assert plan["production_put_delete"] is False
    assert plan["archive_touched"] is False
    assert "GetObject" in plan["read_operations"]
    assert "PutObject" in plan["forbidden_operations"]
    assert "DeleteObject" in plan["forbidden_operations"]
    assert plan["write_path"] == "IN_MEMORY_REHEARSAL_ONLY"
