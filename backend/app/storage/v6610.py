"""Rebuild the approved index from R2 alone. Never trust a key from LIST before pinning."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from functools import lru_cache
import json
import os
from threading import Lock

from botocore.config import Config

from app.archive.bzzoiro_reader import read_r2_bzzoiro_archive
from app.jobs.v667_transfer import BUCKET, PREFIX, PATH, Object, digest, index_bytes, get_verified
from app.storage.r2 import R2ObjectStore
from app.storage.r2_daily import canonical, instant
from app.storage.r2_prediction_ledger import validate_probabilities

INDEX_SHA = "6de2de0bd20d2e060825203e97daf0b04867e0a09cebdc99476e862a2c95d44a"
HISTORY_SHA = "e7ce7e1aa5b54b64d2abaef420bcf61502ab6703fdb21b73fa57054bb3e445f7"
_lock = Lock()


def enabled():
    return os.getenv("MA_ANALIZ_STORAGE_MODE") == "r2_only" and os.getenv("MA_ANALIZ_V6610") == "1"


def open_client():
    web = os.getenv("MA_ANALIZ_R2_READ_ONLY") == "1"
    store = R2ObjectStore(client_config=Config(connect_timeout=20 if web else 4, read_timeout=30 if web else 10,
                          retries={"total_max_attempts": 2 if web else 1}, s3={"addressing_style": "path"}))
    if store.bucket != BUCKET:
        store.client.close()
        raise ValueError("R2_BUCKET_MISMATCH")
    return store.client


def rebuild(items):
    objects = []
    for item in items:
        key = item["Key"]
        sha, _, path = key.removeprefix(PREFIX).partition("/")
        obj = Object(path, item["Size"], sha)
        if not PATH.fullmatch(path) or key != obj.key:
            raise ValueError("INDEX_SCOPE")
        objects.append(obj)
    if len(objects) != 37 or digest(index_bytes(objects)) != INDEX_SHA:
        raise ValueError("INDEX_INTEGRITY")
    return objects


def load_batch(client):
    page = client.list_objects_v2(Bucket=BUCKET, Prefix=PREFIX, MaxKeys=38)
    if page.get("IsTruncated"):
        raise ValueError("INDEX_LIMIT")
    objects = rebuild(page.get("Contents", []))

    def fetch(obj):
        body = get_verified(client, obj)
        if body is None:
            raise ValueError("MISSING_REMOTE_FILE")
        return obj.path, body

    with ThreadPoolExecutor(max_workers=1 if os.getenv("MA_ANALIZ_R2_READ_ONLY") == "1" else 6) as pool:
        files = dict(pool.map(fetch, objects))
    days, predictions = {}, {}
    for path, body in files.items():
        if path.startswith("daily/") and path.endswith(".json"):
            doc = json.loads(body)
            days[doc["day"]] = doc["matches"]
        if path.startswith("predictions/"):
            saved = json.loads(body)
            p = saved["payload"]
            forecast = p["forecast"]
            if (saved["publishable"] is not False or forecast["publishable"] is not False
                    or saved["sha256"] != digest(canonical(p))
                    or instant(p["created_at"]) >= instant(p["kickoff"])
                    or "evidence/" + forecast["bulletin_sha256"] + ".json" not in files):
                raise ValueError("UNVERIFIED_PREDICTION")
            validate_probabilities(forecast["output"])
            predictions[p["match_id"]] = saved
    rows = {r["id"]: r for values in days.values() for r in values}
    if len(rows) != 49 or len(predictions) != 31 or not predictions.keys() <= rows.keys():
        raise ValueError("BATCH_LINK")
    return dict(days=days, predictions=predictions, settlements={},
                usage=dict(get=len(files), list=1, put=0, delete=0,
                           bytes=sum(map(len, files.values())), index_sha256=INDEX_SHA))


@lru_cache(maxsize=1)
def _cold_start():
    with closing(open_client()) as client:
        from app.storage.daily_packages import extend
        from app.storage.v671 import restore_versions
        base = extend(client, load_batch(client), json.loads(os.getenv("MA_ANALIZ_DAILY_PINS", "{}")))
        pins = json.loads(os.getenv("MA_ANALIZ_V671_PINS", "{}"))
        return restore_versions(client, base, pins) if pins else base


_reader = None

def batch():
    # Immutable, content-addressed data. One verified cold read per server process.
    global _reader
    with _lock:
        base = _cold_start()
        public = os.getenv("MA_ANALIZ_INDEX_PUBLIC_KEY")
        if not public or os.getenv("MA_ANALIZ_WORKER_STATE"):
            return base
        from app.storage.v68 import Reader
        if _reader is None or _reader.base is not base:
            _reader = Reader(base, public)
        return _reader.refresh(open_client)


class ArchiveReader:
    def __init__(self, client):
        self.client = client
        self.sizes = {}
        self.lock = Lock()

    def get_object(self, key):
        result = self.client.get_object(Bucket=BUCKET, Key=key)
        with closing(result["Body"]) as body:
            if not 0 < result["ContentLength"] <= 2_000_000:
                raise ValueError("HISTORY_SIZE")
            value = body.read(result["ContentLength"] + 1)
            if len(value) != result["ContentLength"]:
                raise ValueError("HISTORY_TRUNCATED")
            with self.lock:
                self.sizes[key] = len(value)
            return value


def load_history(client, scopes, usage=None):
    reader = ArchiveReader(client)
    with ThreadPoolExecutor(max_workers=1 if os.getenv("MA_ANALIZ_R2_READ_ONLY") == "1" else 6) as pool:
        result = dict(zip(scopes, pool.map(lambda pair: read_r2_bzzoiro_archive(reader, *pair), scopes)))
    if usage is not None:
        usage["get"] += len(reader.sizes)
        usage["bytes"] += sum(reader.sizes.values())
    return result
