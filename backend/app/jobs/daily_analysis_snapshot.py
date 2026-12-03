"""Immutable daily analysis snapshot primitives; production writes require separate approval.

This module does not run on a schedule or contact PostgreSQL/R2 by itself.
A future authorized job must supply verified archive evidence and a documented
reuse grant. A caller-supplied boolean is *not* sufficient evidence.
"""
from __future__ import annotations

from datetime import date, datetime
from hashlib import sha256
import json
import re

from app.analysis.r2_match_analysis import team_key
from app.jobs.european_league_r2 import source_versions
from app.storage.r2 import InMemoryObjectStore, ObjectStore

DAILY_MODEL = "advanced-descriptive-v1"
DAILY_MAX_BYTES = 4 * 1024 * 1024
HEX_SHA = re.compile(r"^[0-9a-f]{64}$")
LEAGUES = {"de.bl1", "en.pl", "es.1", "it.1", "fr.1", "be.1", "tr.1"}


def canonical(value) -> bytes:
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


def daily_prefix(league, season, day, home, away):
    match = sha256(canonical({"home": team_key(home), "away": team_key(away)})).hexdigest()
    return (f"analysis-snapshots/v2/season={season}/league={league}/date={day}"
            f"/match={match}/model={DAILY_MODEL}/")


def input_archive_sha256(receipts, technical):
    source = sorted(receipts.values(), key=lambda r: r["manifest_key"])
    combined = {"source": source, "technical": technical} if technical else source
    return sha256(canonical(combined)).hexdigest()


def validate_daily(entry):
    if entry["model_version"] != DAILY_MODEL or not all(
        isinstance(entry.get(key), str) and entry[key]
        for key in ("match_id", "home_team_id", "away_team_id")
    ):
        raise ValueError("DAILY_SNAPSHOT_IDENTITY_INVALID")
    evidence = entry["evidence"]
    receipts = evidence["receipts"]
    fixture = evidence["fixture"]
    technical = evidence.get("technical", [])
    if (receipts[fixture["manifest_key"]] != fixture
            or set(receipts) != set(evidence["history"]) | {fixture["manifest_key"]}
            or fixture["licence_url"] != entry["permission_reference"]
            or input_archive_sha256(receipts, technical) != evidence["verified_archive_sha256"]):
        raise ValueError("DAILY_SOURCE_RECEIPT_MISMATCH")
    approved = {(pin.revision, pin.url, pin.licence, pin.licence_url)
                for pin in source_versions(entry["league"], entry["season"]) if pin.licence == "CC0-1.0"}
    for key, receipt in receipts.items():
        grant = tuple(receipt[field] for field in ("revision", "source_url", "licence", "licence_url"))
        if (key != receipt["manifest_key"] or grant not in approved
                or any(not HEX_SHA.fullmatch(receipt[field])
                       for field in ("manifest_sha256", "parquet_sha256", "raw_sha256"))):
            raise ValueError("DAILY_SOURCE_RECEIPT_INVALID")
    report = entry["analysis"]["report"]
    for receipt in technical:
        if (not HEX_SHA.fullmatch(receipt["sha256"]) or not receipt["permission_reference"].startswith("https://")
                or datetime.fromisoformat(receipt["verified_at"]) >= datetime.fromisoformat(report["cutoff"])):
            raise ValueError("DAILY_TECHNICAL_RECEIPT_INVALID")
    if (report["status"] not in {"AVAILABLE", "INSUFFICIENT_DATA", "INSUFFICIENT_TEMPORAL_EVIDENCE"}
            or report["mode"] != "historical" or report["cutoff"][:10] != entry["day"]
            or [row["team"] for row in report["teams"]] != [entry["home_team"], entry["away_team"]]
            or (report["status"] != "AVAILABLE" and report["assessment"] is not None)):
        raise ValueError("DAILY_ANALYSIS_REPORT_INVALID")


def snapshot_key(entry: dict) -> str:
    validate(entry)
    if entry.get("schema_version") == 2:
        validate_daily(entry)
        prefix = daily_prefix(entry["league"], entry["season"], entry["day"],
                              entry["home_team"], entry["away_team"])
        return f"{prefix}source={entry['evidence']['verified_archive_sha256']}.json"
    identity = {key: entry[key] for key in ("league", "season", "day", "home_team",
                                          "away_team", "model_version")}
    match_digest = sha256(canonical(identity)).hexdigest()
    input_digest = entry["evidence"]["verified_archive_sha256"]
    return (f"analysis-snapshots/season={entry['season']}/league={entry['league']}"
            f"/date={entry['day']}/match={match_digest}/source={input_digest}.json")


def save_snapshot(store: ObjectStore, entry: dict, *, authorized: bool = False) -> dict:
    """Exercise the immutable write contract in an isolated in-memory store."""
    if not authorized or type(store) is not InMemoryObjectStore:
        raise PermissionError("DAILY_ANALYSIS_WRITE_NOT_APPROVED")
    return _write_snapshot(store, entry)


def _write_snapshot(store, entry):
    key = snapshot_key(entry)
    body = canonical(entry)
    if len(body) > DAILY_MAX_BYTES:
        raise ValueError("ANALYSIS_SNAPSHOT_TOO_LARGE")
    digest = sha256(body).hexdigest()
    existing = store.head_object(key)
    if existing:
        if existing.size != len(body):
            raise RuntimeError("ANALYSIS_SNAPSHOT_CONFLICT")
        current = store.get_object_bounded(key, len(body))
        if current != body or sha256(current).hexdigest() != digest:
            raise RuntimeError("ANALYSIS_SNAPSHOT_CONFLICT")
        return {"status": "IDEMPOTENT_REUSED", "key": key, "sha256": digest, "bytes": len(body)}
    status = "ARCHIVED"
    try:
        store.put_object_if_absent(key, body, content_type="application/json",
                                   metadata={"sha256": digest, "schema-version": str(entry.get("schema_version", 1))})
    except FileExistsError:
        status = "IDEMPOTENT_REUSED"
    saved = store.get_object_bounded(key, len(body))
    if saved != body or sha256(saved).hexdigest() != digest:
        raise RuntimeError("ANALYSIS_SNAPSHOT_CONFLICT" if status == "IDEMPOTENT_REUSED"
                           else "ANALYSIS_SNAPSHOT_READBACK_FAILED")
    return {"status": status, "key": key, "sha256": digest, "bytes": len(body)}


def read_snapshot(store: ObjectStore, key: str, expected_sha256: str) -> dict:
    if not HEX_SHA.fullmatch(expected_sha256):
        raise ValueError("INVALID_RECEIPT")
    body = store.get_object(key)
    return decode_snapshot(key, expected_sha256, body)


def decode_snapshot(key, expected_sha256, body):
    if sha256(body).hexdigest() != expected_sha256:
        raise RuntimeError("ANALYSIS_SNAPSHOT_CHECKSUM_MISMATCH")
    entry = json.loads(body)
    if not isinstance(entry, dict) or snapshot_key(entry) != key:
        raise RuntimeError("ANALYSIS_SNAPSHOT_IDENTITY_MISMATCH")
    return entry


def read_daily_snapshot(store, key, expected_sha256=None):
    head = store.head_object(key)
    if expected_sha256 is None and head:
        expected_sha256 = (head.metadata or {}).get("sha256")
    if (head is None or not isinstance(expected_sha256, str) or not HEX_SHA.fullmatch(expected_sha256)
            or (head.metadata or {}).get("sha256") != expected_sha256
            or head.metadata.get("schema-version") != "2"
            or not 0 < head.size <= DAILY_MAX_BYTES
            or not isinstance(head.last_modified, datetime) or head.last_modified.utcoffset() is None):
        raise ValueError("DAILY_SNAPSHOT_RECEIPT_INVALID")
    body = store.get_object_bounded(key, head.size)
    if len(body) != head.size:
        raise ValueError("DAILY_SNAPSHOT_SIZE_MISMATCH")
    return decode_snapshot(key, expected_sha256, body), head.last_modified


def lookup_daily_snapshot(store, league, season, day, home, away, match_id):
    prefix = daily_prefix(league, season, day, home, away)
    candidates = store.list_objects_bounded(prefix, 32)
    if not candidates:
        return None
    if any(not isinstance(item.last_modified, datetime) or item.last_modified.utcoffset() is None
           for item in candidates):
        raise ValueError("DAILY_SNAPSHOT_TIMESTAMP_INVALID")
    newest = max(item.last_modified for item in candidates)
    latest = [item for item in candidates if item.last_modified == newest]
    if len(latest) != 1:
        raise ValueError("AMBIGUOUS_DAILY_SNAPSHOT")
    selected = latest[0]
    entry, generated = read_daily_snapshot(store, selected.key)
    if generated != newest or (match_id is not None and entry["match_id"] != match_id):
        raise ValueError("DAILY_SNAPSHOT_SCOPE_MISMATCH")
    evidence = entry["evidence"]
    report = dict(entry["analysis"]["report"])
    latest = report.pop("latest_input_observation", None)
    input_urls = report.pop("input_source_urls", [])
    return {
        "league": league, "season": season, "model_version": DAILY_MODEL,
        "match": {"id": entry["match_id"], "date": entry["day"], "home_team": entry["home_team"],
                  "away_team": entry["away_team"], "kickoff_time": None, "kickoff_status": "UNKNOWN"},
        "analysis_delivery": "SNAPSHOT", "generated_at": generated.isoformat(), "observation_cutoff": report["cutoff"],
        "source_evidence": {"archive": "VERIFIED_R2_SOURCE_REPORTED",
                            "fixture_source_url": evidence["fixture"]["source_url"],
                            "fixture_observed_at": evidence["fixture"]["observed_at"],
                            "input_source_urls": input_urls, "latest_input_observation": latest,
                            "fixture_revision": evidence["fixture"]["revision"],
                            "input_revisions": sorted({r["revision"] for r in evidence["receipts"].values()}),
                            "input_archive_sha256": evidence["verified_archive_sha256"],
                            "technical_sources": sorted({r["source_url"] for r in evidence.get("technical", [])})},
        **report,
    }
