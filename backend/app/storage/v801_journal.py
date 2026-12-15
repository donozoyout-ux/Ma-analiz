"""Append-only R2-compatible worker journal. No production client or scheduler.

A fixed key per revision prevents two writers from claiming the same revision.
A separate single-worker handoff is still required before running provider calls.
"""
from datetime import date, datetime, timezone
from hashlib import sha256
from contextlib import closing
import json
import re

from app.storage.r2_daily import canonical
from app.storage.v68 import BUCKET
from botocore.exceptions import ClientError

PREFIX = "v80/worker-journal/"
MAX = 10**15 - 1
LIMIT = 32_000_000
HEX = re.compile(r"[0-9a-f]{64}")


def digest(raw):
    return sha256(raw).hexdigest()


def scope(name):
    if name == "state":
        return PREFIX + "state/"
    if name.startswith("quota/"):
        stamp = name[6:]
        if date.fromisoformat(stamp).isoformat() == stamp:
            return PREFIX + name + "/"
    raise ValueError("JOURNAL_SCOPE")


class Journal:
    def __init__(self, store, name):
        self.store, self.name = store, name
        self.prefix = scope(name)

    def key(self, revision):
        if type(revision) is not int or not 1 <= revision <= MAX:
            raise ValueError("JOURNAL_REVISION")
        return f"{self.prefix}{MAX-revision:015d}.json"

    def load(self, key):
        if not key.startswith(self.prefix) or not re.fullmatch(r"[0-9]{15}\.json", key[len(self.prefix):]):
            raise ValueError("JOURNAL_KEY")
        obj = self.store.get_object(Bucket=BUCKET, Key=key)
        with closing(obj["Body"]) as stream:
            if not 0 < obj["ContentLength"] <= LIMIT:
                raise ValueError("JOURNAL_SIZE")
            raw = stream.read(LIMIT+1)
        if len(raw) != obj["ContentLength"]:
            raise ValueError("JOURNAL_LENGTH")
        doc = json.loads(raw)
        body = doc["body"]
        if (canonical(doc) != raw or doc["sha256"] != digest(canonical(body))
                or body["schema"] != 1 or body["name"] != self.name
                or key != self.key(body["revision"])
                or not isinstance(body["payload"], dict)):
            raise ValueError("JOURNAL_INTEGRITY")
        parent = body["parent"]
        if (body["revision"] == 1 and parent is not None
                or body["revision"] > 1 and (not isinstance(parent,str) or not HEX.fullmatch(parent))):
            raise ValueError("JOURNAL_PARENT")
        return doc

    def head(self):
        listing = self.store.list_objects_v2(Bucket=BUCKET, Prefix=self.prefix, MaxKeys=2)
        items = listing.get("Contents", [])
        if not items:
            if listing.get("IsTruncated"):
                raise ValueError("JOURNAL_LIST")
            return None
        latest = self.load(items[0]["Key"])
        revision = latest["body"]["revision"]
        if revision > 1:
            if len(items) != 2 or items[1]["Key"] != self.key(revision-1):
                raise ValueError("JOURNAL_GAP")
            previous = self.load(items[1]["Key"])
            if latest["body"]["parent"] != previous["sha256"]:
                raise ValueError("JOURNAL_LINEAGE")
        elif len(items) != 1 or listing.get("IsTruncated"):
            raise ValueError("JOURNAL_LIST")
        return latest

    def append(self, expected, payload):
        current = self.head()
        if current != expected:
            raise RuntimeError("JOURNAL_STALE_WRITER")
        revision = 1 if current is None else current["body"]["revision"]+1
        body = dict(schema=1,name=self.name,revision=revision,
                    parent=current["sha256"] if current else None,payload=payload)
        doc = dict(body=body,sha256=digest(canonical(body)))
        raw = canonical(doc)
        if not 0 < len(raw) <= LIMIT:
            raise ValueError("JOURNAL_SIZE")
        key = self.key(revision)
        try:
            self.store.put_object(Bucket=BUCKET,Key=key,Body=raw,IfNoneMatch="*")
        except FileExistsError as exc:
            raise RuntimeError("JOURNAL_CONCURRENT_WRITER") from exc
        except ClientError as exc:
            if exc.response.get("ResponseMetadata",{}).get("HTTPStatusCode") == 412:
                raise RuntimeError("JOURNAL_CONCURRENT_WRITER") from exc
            raise
        saved = self.load(key)
        if canonical(saved) != raw:
            raise ValueError("JOURNAL_READBACK")
        return saved


class DurableQuota:
    """Reserve before HTTP. A crash after reservation consumes the reservation."""
    def __init__(self, store, day, limit):
        if type(limit) is not int or not 1 <= limit <= 6000:
            raise ValueError("QUOTA_LIMIT")
        self.day, self.limit = day, limit
        self.journal = Journal(store, "quota/"+day)

    def _read(self):
        head = self.journal.head()
        payload = head["body"]["payload"] if head else dict(day=self.day,limit=self.limit,requests=0,blocked=False)
        if (payload["day"] != self.day or payload["limit"] != self.limit
                or type(payload["requests"]) is not int or not 0 <= payload["requests"] <= self.limit
                or type(payload["blocked"]) is not bool):
            raise ValueError("QUOTA_STATE")
        return head, payload

    def reserve(self):
        head, p = self._read()
        if p["blocked"] or p["requests"] >= self.limit:
            raise RuntimeError("PERSISTENT_QUOTA_EXHAUSTED")
        return self.journal.append(head,dict(p,requests=p["requests"]+1))

    def block(self):
        head,p = self._read()
        return head if p["blocked"] else self.journal.append(head,dict(p,blocked=True))

    def status(self):
        return self._read()[1]
