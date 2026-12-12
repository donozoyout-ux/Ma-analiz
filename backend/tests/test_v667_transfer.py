"""No network or user data. Exercise the complete transfer protocol with an in-memory R2."""
import csv
from io import BytesIO, StringIO
import json
from types import SimpleNamespace

from botocore.exceptions import ClientError
import pytest

from app.jobs import v667_transfer as t
from app.jobs.v666_daily import run
from app.storage.r2_prediction_ledger import entries

ENDPOINT = "https://" + "a"*32 + ".r2.cloudflarestorage.com"


def error(code, status):
    return ClientError({"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}, "mock")


class Memory:
    meta = SimpleNamespace(endpoint_url=ENDPOINT)

    def __init__(self):
        self.data = {}
        self.puts = []
        self.gets = []
        self.fail_at = None
        self.race = None
        self.corrupt = False

    def list_objects_v2(self, *, Bucket, Prefix, MaxKeys):
        assert (Bucket, Prefix, MaxKeys) == ("sdfgdsgdg", "v666/isolated/", 1)
        return {}

    def get_object(self, *, Bucket, Key):
        assert Bucket == "sdfgdsgdg" and Key.startswith("v666/isolated/")
        self.gets.append(Key)
        if Key not in self.data:
            raise error("NoSuchKey", 404)
        data = self.data[Key]
        return {"ContentLength": len(data), "Body": BytesIO(data)}

    def put_object(self, *, Bucket, Key, Body, IfNoneMatch, ContentType, Metadata):
        assert Bucket == "sdfgdsgdg" and Key.startswith("v666/isolated/")
        assert IfNoneMatch == "*" and Metadata == {"sha256": t.digest(Body)}
        assert Key not in self.data
        self.puts.append(Key)
        if self.race:
            self.data[Key] = Body if self.race == "same" else b"bad"
            self.race = None
            raise error("PreconditionFailed", 412)
        self.data[Key] = b"x" * len(Body) if self.corrupt else Body
        if len(self.puts) == self.fail_at:
            raise TimeoutError("lost response")


@pytest.fixture
def batch(tmp_path, monkeypatch):
    monkeypatch.setattr(t.os, "fsync", lambda fd: None)
    source, frozen = tmp_path/"source", tmp_path/"frozen"
    files = {f"daily/2026-12-{d}.{ext}": b"{}" for d in (12, 13) for ext in ("json", "parquet")}
    for day in (12, 13):
        body = str(day).encode()
        files[f"evidence/{t.digest(body)}.json"] = body
    for i in range(31):
        mid = f"00000000-0000-0000-0000-{i:012d}"
        p = dict(match_id=mid, created_at="2026-12-12T09:00:00Z", kickoff="2026-12-12T10:00:00Z",
                 forecast=dict(publishable=False, output={"1X2": [0.5, 0.2, 0.3]}))
        files[f"predictions/{mid}.json"] = t.canonical(dict(kind="prediction", payload=p,
                                                          publishable=False, sha256=t.digest(t.canonical(p))))
    files["daily/2026-12-12.parquet"] += b"x" * (163072 - sum(map(len, files.values())))
    stream = StringIO()
    writer = csv.writer(stream)
    writer.writerow(["dosya", "bayt", "sha256", "hedef"])
    items = []
    for path, data in files.items():
        obj = t.Object(path, len(data), t.digest(data))
        writer.writerow([path, obj.size, obj.sha, obj.key])
        items.append(dict(key=obj.key, size_bytes=obj.size, sha256=obj.sha))
        t.immutable(source/path, data)
        t.immutable(source/(path+".sha256"), obj.sha.encode())
    report = t.canonical(dict(plan=dict(files=items, bytes=163072)))
    raw = stream.getvalue().encode()
    monkeypatch.setattr(t, "REPORT", t.digest(report))
    monkeypatch.setattr(t, "CSV", t.digest(raw))
    t.immutable(source/t.PLAN, raw)
    t.immutable(source/"report.json", report)
    t.immutable(source/"report.json.sha256", t.REPORT.encode())
    assert t.prepare(source, frozen) == 37
    return frozen


def test_profile_never_blends_credentials(tmp_path):
    path = tmp_path/".env"
    first = f"R2_ENDPOINT={ENDPOINT}\nR2_BUCKET=sports-analytics\nR2_ACCESS_KEY_ID=wrong\nR2_SECRET_ACCESS_KEY=x\n"
    second = f"R2_ENDPOINT={ENDPOINT}\nR2_BUCKET='sdfgdsgdg'\nR2_ACCESS_KEY_ID=right\n"
    valid = second + "R2_SECRET_ACCESS_KEY=y\n"
    for value in (first+valid, valid+first):
        path.write_text(value)
        assert t.profile(path)["R2_ACCESS_KEY_ID"] == "right"
    for value in (first, first+second, valid+valid, valid+"R2_BUCKET=sports-analytics\n",
                  valid.replace(ENDPOINT, ENDPOINT+".example.org")):
        path.write_text(value)
        with pytest.raises(ValueError):
            t.profile(path)


def test_inspection_and_approval(batch):
    remote = Memory()
    result = t.process(remote, batch)
    assert result["missing_bytes"] == 163072 and result["objects"] == 37
    assert result["bucket"] == "sdfgdsgdg" and result["prefix"] == "v666/isolated/"
    old_scope = t.digest(t.canonical([t.urlsplit(ENDPOINT).hostname, "sports-analytics",
                                      t.PREFIX, t.CSV, t.REPORT, "If-None-Match: *"]))
    for bad in ("true", t.REPORT, old_scope, t.approval_id("https://elsewhere.example")):
        with pytest.raises(PermissionError):
            t.process(remote, batch, approval=bad)
    assert not remote.puts and len(remote.gets) == 37


def test_restart_after_uncertain_write_and_verified_skip(batch):
    remote = Memory()
    remote.fail_at = 6
    with pytest.raises(TimeoutError):
        t.process(remote, batch, approval=t.approval_id(ENDPOINT))
    result = t.process(remote, batch, approval=t.approval_id(ENDPOINT))
    assert result["verified_existing"] == 6 and result["created"] == 31
    assert t.process(remote, batch, approval=t.approval_id(ENDPOINT))["verified_existing"] == 37
    assert len(remote.puts) == len(set(remote.puts)) == 37
    for obj, body in t.load(batch).items():
        assert t.indexed_read(remote, batch, obj.path) == body
    with pytest.raises(ValueError, match="OUTSIDE_BATCH"):
        t.indexed_read(remote, batch, "../quarantine")
    old = json.loads((batch/t.INDEX).read_bytes())
    old["bucket"] = "sports-analytics"
    (batch/t.INDEX).write_bytes(t.canonical(old))
    with pytest.raises(ValueError, match="INDEX_CONFLICT"):
        t.process(remote, batch)
    with pytest.raises(ValueError, match="INDEX_CONFLICT"):
        t.indexed_read(remote, batch, "daily/2026-12-12.json")


def test_last_conflict_blocks_all_writes(batch):
    remote = Memory()
    obj = t.pinned(batch)[-1]
    remote.data[obj.key] = b"0"*obj.size
    with pytest.raises(ValueError, match="CONTENT_CONFLICT"):
        t.process(remote, batch, approval=t.approval_id(ENDPOINT))
    assert not remote.puts


@pytest.mark.parametrize("code,status", [("NoSuchBucket", 404), ("AccessDenied", 403), ("404", 404)])
def test_fail_closed(batch, code, status):
    class Blocked(Memory):
        def get_object(self, **kwargs):
            raise error(code, status)
    remote = Blocked()
    with pytest.raises(ClientError):
        t.process(remote, batch, approval=t.approval_id(ENDPOINT))
    assert not remote.puts


@pytest.mark.parametrize("mode", ["same", "different", "corrupt"])
def test_races_and_readback(batch, mode):
    remote = Memory()
    if mode == "same":
        remote.race = mode
        assert t.process(remote, batch, approval=t.approval_id(ENDPOINT))["raced"] == 1
        assert len(remote.gets) == 74
    else:
        if mode == "corrupt":
            remote.corrupt = True
        else:
            remote.race = mode
        with pytest.raises(ValueError):
            t.process(remote, batch, approval=t.approval_id(ENDPOINT))
        assert len(remote.puts) == 1


@pytest.mark.parametrize("name", [t.PLAN, "report.json", "daily/2026-12-13.json"])
def test_tampering_before_network(batch, name):
    remote = Memory()
    (batch/name).write_bytes(b"bad")
    with pytest.raises(ValueError):
        t.process(remote, batch, approval=t.approval_id(ENDPOINT))
    assert not remote.gets and not remote.puts


def test_seed_preserves_ledger_and_frozen_days(batch, tmp_path):
    work = tmp_path/"next"
    t.seed_next(batch, work)
    t.seed_next(batch, work)
    originals = list(entries(t.PersistentObjectStore(work), "prediction"))
    assert len(originals) == 31
    for saved in originals:
        path = "predictions/" + saved["payload"]["match_id"] + ".json"
        assert t.canonical(saved) == (batch/path).read_bytes()
    with pytest.raises(ValueError, match="APPROVED_BATCH"):
        run(None, None, tmp_path/"history", batch)
