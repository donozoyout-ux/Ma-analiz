"""Immutable daily analysis snapshot primitives; production writes require separate approval.

This module does not run on a schedule or contact PostgreSQL/R2 by itself.
A future authorized job must supply verified archive evidence and a documented
reuse grant. A caller-supplied boolean is *not* sufficient evidence.
"""
from __future__ import annotations

from datetime import date
from hashlib import sha256
import json
import re

from app.storage.r2 import ObjectStore

HEX_SHA = re.compile(r"^[0-9a-f]{64}$")
LEAGUES = {"de.bl1", "en.pl", "es.1", "it.1", "fr.1", "be.1", "tr.1"}


def canonical(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def validate(entry: dict) -> None:
    """Fail closed: require source evidence and explicit permission reference."""
    if entry.get("league") not in LEAGUES:
        raise ValueError("UNSUPPORTED_LEAGUE")
    try:
        day = date.fromisoformat(entry["day"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("INVALID_DAY") from exc
    if day.isoformat() != entry["day"]:
        raise ValueError("INVALID_DAY")
    season = entry.get("season")
    if season != f"{day.year if day.month >= 7 else day.year-1}-{day.year+1 if day.month >= 7 else day.year}":
        raise ValueError("SEASON_MISMATCH")
    for field in ("home_team", "away_team", "model_version", "permission_reference"):
        if not isinstance(entry.get(field), str) or not entry[field].strip() or len(entry[field]) > 200:
            raise ValueError("MISSING_" + field.upper())
    if entry["home_team"].casefold() == entry["away_team"].casefold():
        raise ValueError("INVALID_TEAMS")
    evidence = entry.get("evidence")
    if not isinstance(evidence, dict):
        raise ValueError("MISSING_VERIFIED_EVIDENCE")
    if not HEX_SHA.fullmatch(str(evidence.get("verified_archive_sha256", ""))):
        raise ValueError("MISSING_VERIFIED_ARCHIVE_SHA")
    if evidence.get("status") != "VERIFIED" or evidence.get("reuse_grant") != "APPROVED":
        raise ValueError("SOURCE_OR_REUSE_NOT_VERIFIED")
    if evidence.get("observed_before_cutoff") is not True:
        raise ValueError("POINT_IN_TIME_NOT_VERIFIED")
    if not isinstance(entry.get("analysis"), dict) or entry["analysis"].get("status") != "ANALYZED":
        raise ValueError("NO_VERIFIED_ANALYSIS")
    # This validator is a second guard, NOT a substitute for the future job
    # reading source permissions and immutable R2 receipts itself.
    canonical(entry)


def snapshot_key(entry: dict) -> str:
    validate(entry)
    identity = {key: entry[key] for key in ("league", "season", "day", "home_team",
                                          "away_team", "model_version")}
    match_digest = sha256(canonical(identity)).hexdigest()
    input_digest = entry["evidence"]["verified_archive_sha256"]
    return (f"analysis-snapshots/season={entry['season']}/league={entry['league']}"
            f"/date={entry['day']}/match={match_digest}/source={input_digest}.json")


def save_snapshot(store: ObjectStore, entry: dict, *, authorized: bool = False) -> dict:
    """Idempotent write-once primitive. Never overwrite, delete or fake a source receipt.

    Not attached to public API, cron, or production R2. Authorized callers must
    independently verify source license/receipt and use a reviewed write gate.
    """
    if not authorized:
        raise PermissionError("DAILY_ANALYSIS_WRITE_NOT_APPROVED")
    key = snapshot_key(entry)
    body = canonical(entry)
    digest = sha256(body).hexdigest()
    existing = store.head_object(key)
    if existing:
        current = store.get_object(key)
        if current != body or sha256(current).hexdigest() != digest:
            raise RuntimeError("ANALYSIS_SNAPSHOT_CONFLICT")
        return {"status": "IDEMPOTENT_REUSED", "key": key, "sha256": digest, "bytes": len(body)}
    try:
        store.put_object_if_absent(key, body, content_type="application/json",
                                   metadata={"sha256": digest, "schema-version": "1"})
    except FileExistsError:
        current = store.get_object(key)
        if current != body:
            raise RuntimeError("ANALYSIS_SNAPSHOT_CONFLICT") from None
    saved = store.get_object(key)
    if saved != body or sha256(saved).hexdigest() != digest:
        raise RuntimeError("ANALYSIS_SNAPSHOT_READBACK_FAILED")
    return {"status": "ARCHIVED", "key": key, "sha256": digest, "bytes": len(body)}


def read_snapshot(store: ObjectStore, key: str, expected_sha256: str) -> dict:
    if not HEX_SHA.fullmatch(expected_sha256):
        raise ValueError("INVALID_RECEIPT")
    body = store.get_object(key)
    if sha256(body).hexdigest() != expected_sha256:
        raise RuntimeError("ANALYSIS_SNAPSHOT_CHECKSUM_MISMATCH")
    entry = json.loads(body)
    if not isinstance(entry, dict) or snapshot_key(entry) != key:
        raise RuntimeError("ANALYSIS_SNAPSHOT_IDENTITY_MISMATCH")
    return entry
