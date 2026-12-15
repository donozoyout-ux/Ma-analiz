"""Offline release builder. No R2 writer or scheduler in the web process."""
from hashlib import sha256
from io import BytesIO
from contextlib import closing
from botocore.exceptions import ClientError
from json import loads

import pyarrow.parquet as pq
from app.core.config import get_settings
from app.jobs import v6610_daily as worker, v671_daily
from app.jobs.v666_daily import parquet
from app.storage import v671, v68
from app.storage.r2_daily import canonical


def sha(raw):
    return sha256(raw).hexdigest()


def immutable(path, raw):
    path.parent.mkdir(exist_ok=True, parents=True)
    if not path.exists():
        tmp = path.with_suffix(".partial")
        tmp.write_bytes(raw)
        tmp.replace(path)
    if path.read_bytes() != raw:
        raise ValueError("OUTBOX_CONFLICT")


def build(folder, state, signer, version):
    pins, columns, objects = {}, {}, []
    seen = set()

    def add(key, raw):
        immutable(folder/key, raw)
        objects.append(dict(key=key, sha256=sha(raw), size=len(raw)))

    days = sorted(state["days"])[-92:]
    for day in days:
        rows = state["days"][day]
        for row in rows:
            if row["id"] in seen:
                raise ValueError("DUPLICATE_MATCH")
            seen.add(row["id"])
        raw = v671.package(state, day)
        pins[day] = sha(raw)
        add(v671.key(day, pins[day]), raw)
        buf = parquet(rows)
        columns[day] = sha(buf)
        add(f"v79/daily/{day}/{sha(buf)}.parquet", buf)
    extra = dict(parquet=columns)
    if state.get("last_quota"):
        q = state["last_quota"]
        extra["quota"] = dict(day=q["day"], requests=q["requests"], blocked=q["blocked"],
                              limit=get_settings().bzzoiro_daily_request_limit)
    key, raw = v68.manifest(folder, pins, version, signer, supplement=extra)
    if len(raw) > 16384:
        raise ValueError("INDEX_LENGTH")
    add(key, raw)
    plan = dict(bucket=v68.BUCKET, objects=objects, version=version,
                size=sum(o["size"] for o in objects), delete=False)
    immutable(folder/(sha(canonical(plan))+".json"), canonical(plan))
    return plan


class Sandbox:
    """Exclusive local creates simulate conditional S3 requests across restarts."""
    def __init__(self, root):
        self.root = root

    def put_object(self, *, Bucket, Key, Body, IfNoneMatch):
        if Bucket != v68.BUCKET or IfNoneMatch != "*":
            raise PermissionError
        path = self.root/Key
        path.parent.mkdir(exist_ok=True, parents=True)
        with path.open("xb") as f:
            f.write(Body)

    def get_object(self, *, Bucket, Key):
        if Bucket != v68.BUCKET:
            raise PermissionError
        raw = (self.root/Key).read_bytes()
        return dict(Body=BytesIO(raw), ContentLength=len(raw))


def rehearse(root, folder, plan, public, seed):
    store = Sandbox(root)
    return transfer(store, folder, plan, public, seed, approval=sha(canonical(plan)))


def transfer(store, folder, plan, public, seed, *, approval=None):
    """No default client. Require exact scope, signature and digest before any PUT."""
    if (not approval or approval != sha(canonical(plan)) or plan["bucket"] != v68.BUCKET
            or plan["delete"] is not False or plan["size"] != sum(o["size"] for o in plan["objects"])):
        raise PermissionError("PLAN_NOT_APPROVED")
    index = plan["objects"][-1]["key"]
    if not index.startswith(v68.PREFIX) or "/" in index[len(v68.PREFIX):] or ".." in index:
        raise ValueError("INDEX_SCOPE")
    local = Sandbox(folder)
    signed = v68.read_index(local, index, public)
    expected = []
    for day, pin in sorted(signed["pins"].items()):
        column = signed["v79"]["parquet"][day]
        if len(column) != 64 or any(ch not in "0123456789abcdef" for ch in column):
            raise ValueError("COLUMN_PIN")
        expected.extend([v671.key(day, pin), f"v79/daily/{day}/{column}.parquet"])
    if expected + [index] != [o["key"] for o in plan["objects"]] or plan["version"] != signed["version"]:
        raise ValueError("SIGNED_SCOPE")
    validate_copy(local, index, public, seed)
    for obj in plan["objects"]:
        raw = (folder/obj["key"]).read_bytes()
        if sha(raw) != obj["sha256"] or len(raw) != obj["size"]:
            raise ValueError("CHECKSUM")
    writes = 0
    for obj in plan["objects"]:
        key = obj["key"]
        raw = (folder/key).read_bytes()
        if len(raw) != obj["size"] or sha(raw) != obj["sha256"]:
            raise ValueError("CHECKSUM")
        try:
            with closing(store.get_object(Bucket=plan["bucket"], Key=key)["Body"]) as stream:
                if stream.read(len(raw)+1) != raw:
                    raise ValueError("REMOTE_CONFLICT")
            continue
        except FileNotFoundError:
            pass
        except ClientError as error:
            if error.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
                raise
        try:
            store.put_object(Bucket=plan["bucket"], Key=key, Body=raw, IfNoneMatch="*")
            writes += 1
        except FileExistsError:
            pass
        except ClientError as error:
            if error.response["ResponseMetadata"]["HTTPStatusCode"] != 412:
                raise
        with closing(store.get_object(Bucket=plan["bucket"], Key=key)["Body"]) as stream:
            saved = stream.read(len(raw)+1)
        if saved != raw:
            raise ValueError("REMOTE_CONFLICT")
        if key.endswith(".parquet"):
            pq.read_table(BytesIO(saved))
        else:
            loads(saved)
    return writes, validate_copy(store, index, public, seed)


def validate_copy(store, index, public, seed):
    body = v68.read_index(store, index, public)
    restored = v671.restore_versions(store, seed, body["pins"], check=v68.inspect)
    for day, pin in body["v79"]["parquet"].items():
        key = f"v79/daily/{day}/{pin}.parquet"
        with closing(store.get_object(Bucket=v68.BUCKET, Key=key)["Body"]) as stream:
            buf = stream.read(8_388_609)
        if sha(buf) != pin or pq.read_table(BytesIO(buf))["id"].to_pylist() != [
                r["id"] for r in restored["days"][day]]:
            raise ValueError("COLUMN_CONFLICT")
    return restored


def cycle(root, signer):
    """One invocation per five minutes on a single durable worker volume."""
    result = worker.tick(root, technical_review=True)
    # An interruption between tick and stage must retry before signing.
    state = worker.read_file(root/"state.json")
    marker = root/"proposal.json"
    if not state.get("last_run"):
        return result
    if marker.exists() and worker.read_file(marker)["run"] == state["last_run"]:
        return result
    v671_daily.stage(root, result["r2"])
    with worker.exclusive(root):
        state = worker.read_file(root/"state.json")
        version = int(worker.instant(state["last_run"]).timestamp()*1000000) if state.get("last_run") else None
        if version:
            plan = build(root/"outbox", state, signer, version)
            result["proposal"] = sha(canonical(plan))
            worker.checkpoint(marker, dict(run=state["last_run"], proposal=result["proposal"]))
    return result


def main():
    from pathlib import Path
    import os
    from time import sleep
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    if os.getenv("MA_ANALIZ_WEB_READ_ONLY") == "1" or not worker.v6610.enabled():
        raise PermissionError("DEDICATED_WORKER_REQUIRED")
    os.environ["MA_ANALIZ_R2_READ_ONLY"] = "1"
    signer = Ed25519PrivateKey.from_private_bytes(Path(os.environ["WORKER_SIGNING_FILE"]).read_bytes())
    if signer.public_key().public_bytes_raw().hex() != os.environ["MA_ANALIZ_INDEX_PUBLIC_KEY"]:
        raise PermissionError("SIGNER_MISMATCH")
    root = Path(os.environ["WORKER_VOLUME"])
    with worker.exclusive(root/"controller"):
        while True:
            try:
                cycle(root, signer)
            except Exception as error:
                print("WORKER_STOP", type(error).__name__, flush=True)
            sleep(300)


if __name__ == "__main__":
    main()
