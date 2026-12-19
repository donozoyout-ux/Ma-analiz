"""V10.5 R2 read-only integration preparation for virtual coupon history.

Production boundary (hard):
- No PUT/DELETE against production R2 from this module. Writes are rehearsed
  exclusively against InMemoryObjectStore until live R2 permissions, licences
  and recovery are independently reviewed (same discipline as the v6.5 ledger).
- ReadOnlyView exposes read operations only; every mutating method raises
  PermissionError, so an accidentally shared store can never delete or
  overwrite archived objects.
- The 73k-match archive and all existing prefixes are untouched: this module
  only ever reads, and only rehearses under its own v105/ prefix.
"""
from __future__ import annotations

from datetime import datetime
from hashlib import sha256
import json

from app.storage.r2 import InMemoryObjectStore
from app.storage.r2_daily import canonical

PREFIX = "v105/coupon-history/"
MAX_BYTES = 128_000
MAX_RECORDS = 1000
READ_ONLY_OPERATIONS = frozenset({"HeadBucket", "HeadObject", "ListObjectsV2", "GetObject"})
FORBIDDEN_OPERATIONS = frozenset({"PutObject", "DeleteObject", "DeleteObjects",
                                  "DeleteBucket", "PutBucketLifecycle"})


class ReadOnlyViolation(PermissionError):
    code = "R2_PRODUCTION_WRITE_FORBIDDEN"

    def __init__(self, message: str = "R2_PRODUCTION_WRITE_FORBIDDEN"):
        super().__init__(message)


class ReadOnlyView:
    """Read-only facade. Any mutating call raises before touching the store."""

    def __init__(self, store):
        self._store = store

    def get_object(self, key: str) -> bytes:
        return self._store.get_object(key)

    def get_object_bounded(self, key: str, limit: int) -> bytes:
        return self._store.get_object_bounded(key, limit)

    def head_object(self, key: str):
        return self._store.head_object(key)

    def list_objects_bounded(self, prefix: str, limit: int):
        return self._store.list_objects_bounded(prefix, limit)

    def object_exists(self, key: str) -> bool:
        return self._store.object_exists(key)

    def put_object(self, *args, **kwargs):
        raise ReadOnlyViolation()

    def put_object_if_absent(self, *args, **kwargs):
        raise ReadOnlyViolation()

    def put_parquet(self, *args, **kwargs):
        raise ReadOnlyViolation()

    def delete_object(self, *args, **kwargs):
        raise ReadOnlyViolation()


def readonly_view(store) -> ReadOnlyView:
    return ReadOnlyView(store)


def history_key(coupon_id: str, day: str) -> str:
    """Deterministic, validated key for one coupon history snapshot."""
    if not isinstance(coupon_id, str) or not coupon_id.strip() or len(coupon_id) > 64:
        raise ValueError("COUPON_ID_REQUIRED")
    if not isinstance(day, str) or len(day) != 10 or day[4] != "-" or day[7] != "-":
        raise ValueError("HISTORY_DAY_REQUIRED")
    try:
        datetime.fromisoformat(day)  # rejects impossible dates
    except ValueError:
        raise ValueError("HISTORY_DAY_REQUIRED") from None
    return PREFIX + day + "/" + coupon_id.strip() + ".json"


def integration_plan() -> dict:
    """Declared read-only integration plan for review; never executes I/O."""
    return {
        "version": "v10.5",
        "prefix": PREFIX,
        "read_operations": sorted(READ_ONLY_OPERATIONS),
        "forbidden_operations": sorted(FORBIDDEN_OPERATIONS),
        "write_path": "IN_MEMORY_REHEARSAL_ONLY",
        "production_put_delete": False,
        "archive_touched": False,
        "notes": "Live R2 writes require a separate reviewed permission grant; "
                 "the web read-only guard in app.storage.r2.R2ObjectStore stays in force.",
    }


def _envelope(kind: str, payload: dict) -> bytes:
    value = {"kind": kind, "payload": payload, "sha256": sha256(canonical(payload)).hexdigest(),
             "publishable": False, "virtual": True, "real_money": False}
    body = canonical(value)
    if len(body) > MAX_BYTES:
        raise ValueError("HISTORY_BYTE_LIMIT")
    return body


def rehearse_history_snapshot(store, coupon_record: dict) -> dict:
    """Rehearse one coupon-history write against the in-memory adapter only.

    The caller supplies an already-validated coupon record (see
    v105_coupon_engine.VirtualCoupon.as_dict). Production R2 is never touched.
    """
    if not isinstance(store, InMemoryObjectStore):
        raise PermissionError("ISOLATED_REHEARSAL_ONLY")
    if not isinstance(coupon_record, dict) or coupon_record.get("virtual") is not True \
            or coupon_record.get("real_money") is not False:
        raise ValueError("VIRTUAL_RECORD_REQUIRED")
    day = str(coupon_record.get("created_at", ""))[:10]
    key = history_key(str(coupon_record["id"]), day)
    body = _envelope("coupon-history", coupon_record)
    try:
        store.put_object_if_absent(key, body, content_type="application/json",
                                   metadata={"sha256": sha256(body).hexdigest()})
        status = "CREATED"
    except FileExistsError:
        status = "UNCHANGED"
    saved = read_history(store, key)
    if canonical(saved) != body:
        raise ValueError("HISTORY_IMMUTABLE_CONFLICT")
    return {"status": status, "key": key, "sha256": sha256(body).hexdigest()}


def read_history(store, key: str) -> dict:
    """Read and verify one history envelope through the read-only view."""
    view = readonly_view(store)
    body = view.get_object_bounded(key, MAX_BYTES)
    info = view.head_object(key)
    if not info or info.size != len(body) or (info.metadata or {}).get("sha256") != sha256(body).hexdigest():
        raise ValueError("HISTORY_OBJECT_HASH")
    value = json.loads(body)
    if (value.get("kind") != "coupon-history" or value.get("publishable") is not False
            or value.get("virtual") is not True
            or value.get("sha256") != sha256(canonical(value["payload"])).hexdigest()
            or canonical(value) != body):
        raise ValueError("HISTORY_ENVELOPE")
    return value


def list_history(store, *, day: str | None = None, limit: int = MAX_RECORDS) -> list[dict]:
    """Bounded read-only listing of rehearsed history snapshots."""
    if type(limit) is not int or not 1 <= limit <= MAX_RECORDS:
        raise ValueError("HISTORY_LIST_LIMIT")
    prefix = PREFIX + day + "/" if day else PREFIX
    view = readonly_view(store)
    out = []
    for obj in view.list_objects_bounded(prefix, limit):
        record = read_history(store, obj.key)
        if not obj.key.startswith(prefix):
            raise ValueError("HISTORY_KEY_SCOPE")
        out.append(record)
    return out
