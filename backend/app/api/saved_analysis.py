"""Reuse the daily public 10-match analysis. Web process only reads R2."""
from contextlib import closing
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from time import monotonic

from app.api.v107_tracking import IST, BUCKET, open_client, read_document

_pool = ThreadPoolExecutor(max_workers=1)
_lock = Lock()
_current = None
_expiry = 0


def load(day):
    prefix = f"v107/analysis/{day}/"
    with closing(open_client()) as client:
        items = client.list_objects_v2(Bucket=BUCKET, Prefix=prefix, MaxKeys=1).get("Contents", [])
        if not items:
            return {}
        key = items[0]["Key"]
        serial = key.removeprefix(prefix).removesuffix(".json.gz")
        if len(serial) != 13 or not serial.isdecimal() or key != prefix + serial + ".json.gz":
            raise ValueError("analysis scope")
        doc = read_document(client, key)
    if doc["schema"] != 1 or doc["day"] != day:
        raise ValueError("analysis date")
    return doc["items"]


def cached(day):
    global _current, _expiry
    with _lock:
        if _current is None or _current[0] != day or (_current[1].done() and monotonic() >= _expiry):
            _current = day, _pool.submit(load, day)
            _expiry = monotonic() + 180
        future = _current[1]
    return future.result(timeout=1.5)


def saved(uid, day, league, teams, kickoff, status):
    if day != str(datetime.now(IST).date()) or status not in ('SCHEDULED','TIMED','NOT_STARTED','UPCOMING'):
        return None
    try:
        row = cached(day).get(uid)
        if not row or row["league"] != league or row["kickoff"] != kickoff:
            return None
        stamp, start = map(datetime.fromisoformat, (row["at"], kickoff))
        now = datetime.now(IST)
        report = row["report"]
        if (not stamp <= now < start or str(stamp.astimezone(IST).date()) != day
                or report["teams"] != teams or report["id"] != uid or report["day"] != day
                or report["cutoff"] != day or report["state"] != "READY"
                or len(report["metrics"]) != 2 or len(report["sample"]) != 2
                or report.get("publishable") or report.get("training")):
            return None
        return row
    except Exception:
        # Storage outages must not disable live analysis.
        return None


def sufficient(report):
    return all(side.get(k, {}).get("n", 0) >= 5 for side in report["metrics"]
               for k in ("corners", "yellow", "red", "half_corners"))


def combine(report, fresh, state):
    merged = []
    for old, new in zip(report["metrics"], fresh):
        side = dict(old)
        for key, value in new.items():
            if value["n"] >= side.get(key, {}).get("n", 0):
                side[key] = value
        merged.append(side)
    return dict(report, metrics=merged, technical=state)
