"""Immutable, bounded daily-bulletin snapshots. No SQL dependency.

Writing is restricted to the offline rehearsal adapter until live R2
permissions, source licences and recovery have been independently reviewed.
A receipt proves byte integrity, not independently verified match results
or pre-match prediction publication.
"""
from datetime import date, datetime, timezone
import hashlib
import json
import re
from zoneinfo import ZoneInfo

from app.storage.r2 import InMemoryObjectStore

PREFIX = "v63/daily-fixtures/"
MAX_BYTES = 2_000_000
MAX_MATCHES = 500
MAX_VERSIONS = 256
IST = ZoneInfo("Europe/Istanbul")
KEY = re.compile(r"([0-9]{8}T[0-9]{12}Z)-([a-f0-9]{64})\.json")


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def instant(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("BULLETIN_TIMEZONE_REQUIRED")
    return stamp.astimezone(timezone.utc)


def prefix(day):
    if type(day) is not date:
        raise ValueError("BULLETIN_DAY_REQUIRED")
    return PREFIX + day.isoformat() + "/"


def prepare(day, report, observed_at):
    if observed_at.utcoffset() is None:
        raise ValueError("BULLETIN_TIMEZONE_REQUIRED")
    if report["day"] != day.isoformat():
        raise ValueError("BULLETIN_DAY_MISMATCH")
    rows = report["matches"]
    if not isinstance(rows, list) or len(rows) > MAX_MATCHES:
        raise ValueError("BULLETIN_MATCH_LIMIT")
    blocked = {row["league_id"] for row in report["blocked_leagues"]}
    identities, native_ids = set(), set()
    cleaned = []
    for row in rows:
        if row.get("schedule_conflict") or row["league_id"] in blocked:
            raise ValueError("BULLETIN_SOURCE_OR_IDENTITY_BLOCKED")
        if row["date"] != day.isoformat():
            raise ValueError("BULLETIN_DAY_MISMATCH")
        for field in ("id", "league_id", "season", "home_team", "away_team",
                      "source", "source_match_id", "source_url", "licence", "licence_url", "status"):
            if not isinstance(row.get(field), str) or not row[field].strip():
                raise ValueError("BULLETIN_SOURCE_EVIDENCE_REQUIRED")
        if row["home_team"].strip().casefold() == row["away_team"].strip().casefold():
            raise ValueError("BULLETIN_TEAM_CONFLICT")
        source_time = instant(row["source_observed_at"])
        if source_time > observed_at:
            raise ValueError("BULLETIN_FUTURE_EVIDENCE")
        if row.get("kickoff_time") and instant(row["kickoff_time"]).astimezone(IST).date() != day:
            raise ValueError("BULLETIN_KICKOFF_DAY")
        native = (row["source"].removeprefix("R2 / "), row["source_match_id"])
        if row["id"] in identities or native in native_ids:
            raise ValueError("BULLETIN_DUPLICATE_ID")
        identities.add(row["id"])
        native_ids.add(native)
        score = row.get("score")
        if score is not None and (not isinstance(score, (list, tuple)) or len(score) != 2
                                  or any(type(n) is not int or n < 0 for n in score)):
            raise ValueError("BULLETIN_SCORE_INVALID")
        # Preserve the source status. Never turn a reported score into FINAL.
        cleaned.append({k: row[k] for k in (
            "id", "league_id", "league_name", "season", "date", "home_team", "away_team",
            "home_provider_team_id", "away_provider_team_id", "provider_season_id", "provider_status",
            "source", "source_match_id", "source_url", "licence", "licence_url",
            "source_observed_at", "status",
        ) if k in row} | {k: row.get(k) for k in (
            "score", "kickoff_time", "kickoff_istanbul", "archive_day", "source_revision", "source_sha256",
        )})
    return {"schema": 1, "day": day.isoformat(),
            "observed_at": observed_at.astimezone(timezone.utc).isoformat(),
            "matches": sorted(cleaned, key=lambda row: row["id"]),
            "failures": report["failures"], "blocked_leagues": report["blocked_leagues"],
            "verification": "SOURCE_REPORTED_NOT_INDEPENDENT_FINAL",
            "storage_mode": "R2_ONLY"}


def read_snapshot(store, day, key):
    start = prefix(day)
    if not key.startswith(start) or not (match := KEY.fullmatch(key[len(start):])):
        raise ValueError("BULLETIN_KEY_INVALID")
    stamp, expected = match.groups()
    body = store.get_object_bounded(key, MAX_BYTES)
    info = store.head_object(key)
    if (not info or info.size != len(body) or (info.metadata or {}).get("sha256") != expected
            or hashlib.sha256(body).hexdigest() != expected):
        raise ValueError("BULLETIN_HASH_MISMATCH")
    snapshot = json.loads(body)
    observed_at = instant(snapshot["observed_at"])
    if observed_at.strftime("%Y%m%dT%H%M%S%fZ") != stamp:
        raise ValueError("BULLETIN_TIME_MISMATCH")
    if canonical(prepare(day, snapshot, observed_at)) != body:
        raise ValueError("BULLETIN_CONTENT_MISMATCH")
    return snapshot


def rehearse_snapshot(store, day, report, observed_at):
    if type(store) is not InMemoryObjectStore:
        raise PermissionError("ISOLATED_R2_ADAPTER_REQUIRED")
    snapshot = prepare(day, report, observed_at)
    body = canonical(snapshot)
    if len(body) > MAX_BYTES:
        raise ValueError("BULLETIN_BYTE_LIMIT")
    digest = hashlib.sha256(body).hexdigest()
    stamp = observed_at.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    key = prefix(day) + stamp + "-" + digest + ".json"
    try:
        store.put_object_if_absent(key, body, content_type="application/json", metadata={"sha256": digest})
        status = "CREATED"
    except FileExistsError:
        status = "UNCHANGED"
    read_snapshot(store, day, key)
    return {"status": status, "key": key, "sha256": digest, "matches": len(snapshot["matches"])}


def latest_snapshot(store, day, *, now):
    if now.utcoffset() is None:
        raise ValueError("BULLETIN_TIMEZONE_REQUIRED")
    start = prefix(day)
    candidates = {}
    for obj in store.list_objects_bounded(start, MAX_VERSIONS):
        match = KEY.fullmatch(obj.key[len(start):]) if obj.key.startswith(start) else None
        if match is None:
            raise ValueError("BULLETIN_KEY_INVALID")
        stamp = datetime.strptime(match.group(1), "%Y%m%dT%H%M%S%fZ").replace(tzinfo=timezone.utc)
        if stamp > now:
            raise ValueError("BULLETIN_FUTURE_SNAPSHOT")
        candidates.setdefault(stamp, []).append(obj.key)
    if not candidates:
        return None
    newest = candidates[max(candidates)]
    if len(newest) != 1:
        raise ValueError("BULLETIN_VERSION_CONFLICT")
    # Fail closed on corruption; do not silently fall back to an older version.
    return read_snapshot(store, day, newest[0])
