"""Bounded V6 snapshot reader shared by the web API and the offline worker."""
from collections import OrderedDict
from datetime import date
from functools import lru_cache
from hashlib import sha256
import json
from os import getenv
from pathlib import Path
import re
from threading import Lock, RLock
import zlib

from botocore.config import Config

from app.archive.v6_cc0 import APPROVED_MANIFEST_SHA256
from app.storage.r2 import R2ObjectStore

PREFIX = "analysis/v6-snapshots/"
HEX = re.compile(r"[a-f0-9]{64}")
LEAGUE = re.compile(r"[a-z0-9.]{1,32}")
CHANNEL = re.compile(r"[a-z0-9-]{1,32}")
MANIFEST_LIMIT = 2_000_000
BUNDLE_LIMIT = 2_000_000
EXPANDED_LIMIT = 6_000_000
# Payloads are content-addressed. Keep a small number of decoded league bundles.
BUNDLE_CACHE_LIMIT = 6


class SnapshotUnavailable(ValueError):
    pass


def encoded(payload):
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def team_token(parts):
    return encoded(list(parts)).decode()


def manifest_key(digest):
    return f"{PREFIX}manifests/{digest}.json.gz"


def league_key(digest):
    return f"{PREFIX}leagues/{digest}.json.gz"


def unpack(read, key, digest, limit):
    if not isinstance(digest, str) or not HEX.fullmatch(digest):
        raise SnapshotUnavailable("V6_SNAPSHOT_HASH_FORMAT")
    data = read(key, limit)
    if not 0 < len(data) <= limit or sha256(data).hexdigest() != digest:
        raise SnapshotUnavailable("V6_SNAPSHOT_HASH_MISMATCH")
    inflater = zlib.decompressobj(wbits=31)
    try:
        content = inflater.decompress(data, EXPANDED_LIMIT + 1)
        if len(content) > EXPANDED_LIMIT or not inflater.eof or inflater.unused_data:
            raise SnapshotUnavailable("V6_SNAPSHOT_EXPANDED_LIMIT")
        payload = json.loads(content)
    except (ValueError, UnicodeError, zlib.error) as exc:
        raise SnapshotUnavailable("V6_SNAPSHOT_INVALID_ENCODING") from exc
    if not isinstance(payload, dict):
        raise SnapshotUnavailable("V6_SNAPSHOT_SCHEMA")
    return payload


def local_reader(directory):
    root = Path(directory).resolve()

    def read(key, limit):
        path = (root / key).resolve()
        if not path.is_relative_to(root):
            raise SnapshotUnavailable("V6_SNAPSHOT_PATH")
        with path.open("rb") as stream:
            return stream.read(limit + 1)

    return read


class SnapshotRepository:
    def __init__(self, read, digest):
        self.read = read
        self.digest = digest
        self.manifest = None
        self.bundles = OrderedDict()
        self.lock = RLock()

    def open(self):
        if self.manifest is not None:
            return self.manifest
        with self.lock:
            if self.manifest is None:
                raw = unpack(self.read, manifest_key(self.digest), self.digest, MANIFEST_LIMIT)
                if (raw.get("version") != 1 or raw.get("archive_pin") != APPROVED_MANIFEST_SHA256
                        or not HEX.fullmatch(raw.get("data_sha256", "")) or not isinstance(raw.get("days"), dict)):
                    raise SnapshotUnavailable("V6_SNAPSHOT_MANIFEST")
                self.manifest = raw
            return self.manifest

    def day(self, day: date):
        item = self.open()["days"].get(day.isoformat())
        if not item:
            raise SnapshotUnavailable("V6_SNAPSHOT_CUTOFF_UNAVAILABLE")
        return item

    def league(self, day, league):
        if not LEAGUE.fullmatch(league):
            raise SnapshotUnavailable("V6_SNAPSHOT_LEAGUE_FORMAT")
        receipt = self.day(day)["leagues"].get(league)
        if receipt is None:
            return {"teams": {}, "aliases": {}, "frequency": {}}
        with self.lock:
            if receipt in self.bundles:
                self.bundles.move_to_end(receipt)
                return self.bundles[receipt]
            payload = unpack(self.read, league_key(receipt), receipt, BUNDLE_LIMIT)
            if payload.get("day") != day.isoformat() or payload.get("league") != league:
                raise SnapshotUnavailable("V6_SNAPSHOT_LEAGUE_SCOPE")
            self.bundles[receipt] = payload
            if len(self.bundles) > BUNDLE_CACHE_LIMIT:
                self.bundles.popitem(last=False)
            return payload


@lru_cache(maxsize=2)
def object_reader(local_root):
    if local_root:
        return local_reader(local_root)

    store = None
    lock = Lock()

    def remote(key, limit):
        nonlocal store
        if store is None:
            with lock:
                if store is None:
                    store = R2ObjectStore(client_config=Config(
                        connect_timeout=2, read_timeout=3, max_pool_connections=2,
                        retries={"total_max_attempts": 1},
                    ))
        return store.get_object_bounded(key, limit)

    return remote


def snapshot_pin(pin, channel, local_root):
    if not pin and channel:
        if not CHANNEL.fullmatch(channel):
            raise SnapshotUnavailable("V6_SNAPSHOT_CHANNEL")
        key = f"{PREFIX}channels/{channel}.json"
        contents = object_reader(local_root)(key, 1024)
        if len(contents) > 1024:
            raise SnapshotUnavailable("V6_SNAPSHOT_CHANNEL_LIMIT")
        metadata = json.loads(contents)
        if metadata.get("version") != 1:
            raise SnapshotUnavailable("V6_SNAPSHOT_CHANNEL_VERSION")
        pin = metadata.get("manifest_sha256", "")
    if not isinstance(pin, str) or not HEX.fullmatch(pin):
        raise SnapshotUnavailable("V6_SNAPSHOT_NOT_CONFIGURED")
    return pin


@lru_cache(maxsize=1)
def configured_repository(digest, local_root):
    if not HEX.fullmatch(digest):
        raise SnapshotUnavailable("V6_SNAPSHOT_NOT_CONFIGURED")
    return SnapshotRepository(object_reader(local_root), digest)


def repository():
    local_root = getenv("V6_ANALYSIS_SNAPSHOT_DIR", "")
    digest = snapshot_pin(getenv("V6_ANALYSIS_SNAPSHOT_SHA256", ""), getenv("V6_ANALYSIS_SNAPSHOT_CHANNEL", ""), local_root)
    return configured_repository(digest, local_root)
