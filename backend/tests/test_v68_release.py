"""No network. Exercise the signed index and conditional day revision boundary."""
from hashlib import sha256
from time import time_ns

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.storage import v68
from app.storage.v671 import package, key
from test_v671_daily import Fake, seed, DAY


class Store(Fake):
    def list_objects_v2(self, Bucket, Prefix, MaxKeys):
        assert Bucket == v68.BUCKET
        return {"Contents": [{"Key": k} for k in sorted(self.files) if k.startswith(Prefix)][:MaxKeys]}


def stage(folder, version, rows=None):
    doc = package(dict(days={DAY: rows or []}, schedule_changes={}), DAY)
    pin = sha256(doc).hexdigest()
    dest = folder/key(DAY, pin)
    dest.parent.mkdir(exist_ok=True, parents=True)
    if not dest.exists():
        dest.write_bytes(doc)
    return {DAY: pin}


def test_signed_refresh_and_fallback(tmp_path):
    store = Store()
    signer = Ed25519PrivateKey.generate()
    reader = v68.Reader(seed(), signer.public_key().public_bytes_raw().hex())
    v = time_ns()//1000
    pins = stage(tmp_path, v)
    args = store, tmp_path, pins, v, signer
    proposal = v68.publish(*args)
    assert store.writes == 0
    with pytest.raises(PermissionError):
        v68.publish(*args, approval="bad")
    v68.publish(*args, approval=proposal["approval"])
    assert store.writes == 2
    first = reader.poll(store)
    assert reader.version == v and DAY in first["days"]
    # A correctly signed but unreadable newer release must not displace the old one.
    path, raw = v68.manifest(tmp_path, pins, v+1, signer)
    store.files[path] = raw
    store.files[key(DAY, pins[DAY])] = b"corrupt"
    assert reader.poll(store) is first and reader.version == v
    store.files[key(DAY, pins[DAY])] = (tmp_path/key(DAY, pins[DAY])).read_bytes()
    reader.poll(store)
    assert reader.version == v+1
    other = Ed25519PrivateKey.generate()
    path, raw = v68.manifest(tmp_path, pins, v+2, other)
    store.files[path] = raw
    reader.poll(store)
    assert reader.version == v+1
    fresh = v68.Reader(seed(), signer.public_key().public_bytes_raw().hex())
    fresh.poll(store)
    assert fresh.version == v+1


def test_publication_rejects_unsupported_identity(tmp_path):
    pins = stage(tmp_path, 1, [dict(id="fake", league_id="de.bl1", date=DAY, source="unknown")])
    with pytest.raises(ValueError, match="UNLICENSED"):
        v68.manifest(tmp_path, pins, 1, Ed25519PrivateKey.generate())


def test_read_only_storage_blocks_mutation_before_transport(monkeypatch):
    from types import SimpleNamespace
    from app.storage.r2 import R2ObjectStore
    monkeypatch.setenv("MA_ANALIZ_R2_READ_ONLY", "1")
    settings = SimpleNamespace(r2_configured=True, r2_bucket=v68.BUCKET, r2_region="auto",
                               r2_endpoint="https://example.invalid", r2_access_key_id="offline",
                               r2_secret_access_key="offline")
    store = R2ObjectStore(settings=settings)
    def fail(*args, **kwargs):
        pytest.fail("unexpected transport")
    monkeypatch.setattr(store.client._endpoint, "make_request", fail)
    with pytest.raises(PermissionError):
        store.client.put_object(Bucket=v68.BUCKET, Key="offline", Body=b"")
    store.client.close()
