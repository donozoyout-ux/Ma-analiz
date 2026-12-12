"""Immutable daily Parquet receipts, with the manifest as the commit marker."""
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import re

from botocore.exceptions import BotoCoreError, ClientError

from app.archive.team_identity import resolve_verified_team_id
from app.jobs.v511_inventory import norm, pair
from app.providers.v6_daily import ISTANBUL
from app.storage.r2 import parquet_bytes, parquet_row_count, parquet_rows

PREFIX = "daily/v6/"
PART = re.compile(r"daily/v6/league=([a-z0-9.]+)/season=(\d{4}-\d{4})/date=(\d{4}-\d{2}-\d{2})/([a-f0-9]{64})/")
SHA = re.compile(r"[a-f0-9]{64}")


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def partition(match):
    day = match["kickoff"].astimezone(ISTANBUL).date().isoformat()
    key = f"{PREFIX}league={match['league']}/season={match['season']}/date={day}/{match['id']}/"
    if not PART.fullmatch(key):
        raise ValueError("V6_DAILY_PARTITION")
    return key


def archive_row(match):
    final = match["final"]
    evidence = final["evidence"]
    if match["quarantine"] or len({item["source"] for item in evidence}) < 2:
        raise ValueError("V6_DAILY_FINAL_UNVERIFIED")
    day = match["kickoff"].astimezone(ISTANBUL).date().isoformat()
    stats = dict(match["statistics"])
    stats["odds"] = encode(stats["odds"]) if stats.get("odds") is not None else None
    stats["handicap"] = encode(stats["handicap"]) if stats.get("handicap") is not None else None
    half = final["half_time"] or [None, None]
    return {
        "match_id": match["id"], "league": match["league"], "season": match["season"], "date": day,
        "kickoff": match["kickoff"].astimezone(timezone.utc).isoformat(), "home_team": match["home"], "away_team": match["away"],
        "home_score": final["score"][0], "away_score": final["score"][1],
        "half_time_home_score": half[0], "half_time_away_score": half[1],
        "verified_at": match["verified_at"].astimezone(timezone.utc).isoformat(), "field_evidence_json": encode(evidence), **stats,
    }


def check_payload(store, manifest_key, *, receipt=None, expected_row=None):
    prefix = manifest_key.removesuffix("manifest.json")
    scope = PART.fullmatch(prefix)
    if not scope or manifest_key != prefix + "manifest.json":
        raise ValueError("V6_DAILY_MANIFEST_KEY")
    raw = store.get_object(manifest_key)
    if receipt and sha256(raw).hexdigest() != receipt["manifest_sha256"]:
        raise ValueError("V6_DAILY_MANIFEST_HASH")
    manifest = json.loads(raw)
    checksum = manifest["sha256"]
    if (manifest.get("version") != 1 or manifest["row_count"] != 1 or not SHA.fullmatch(checksum)
            or receipt and checksum != receipt["sha256"]
            or manifest["key"] != prefix + f"{checksum}.parquet"):
        raise ValueError("V6_DAILY_MANIFEST_SCOPE")
    payload = store.get_object(manifest["key"])
    if sha256(payload).hexdigest() != checksum or parquet_row_count(payload) != 1:
        raise ValueError("V6_DAILY_PAYLOAD_HASH_OR_COUNT")
    row, = parquet_rows(payload)
    if tuple(row[k] for k in ("league", "season", "date", "match_id")) != scope.groups():
        raise ValueError("V6_DAILY_PAYLOAD_SCOPE")
    if expected_row is not None and row != expected_row:
        raise ValueError("V6_DAILY_IMMUTABLE_CONFLICT")
    return row, manifest, sha256(raw).hexdigest()


def put_once(store, key, content, content_type, metadata):
    try:
        store.put_object_if_absent(key, content, content_type=content_type, metadata=metadata)
    except FileExistsError:
        pass


def publish(store, match, *, now):
    expected = archive_row(match)
    prefix = partition(match)
    marker = prefix + "manifest.json"
    if store.head_object(marker) is None:
        payload = parquet_bytes([expected])
        checksum = sha256(payload).hexdigest()
        key = prefix + f"{checksum}.parquet"
        put_once(store, key, payload, "application/vnd.apache.parquet", {"sha256": checksum, "row-count": "1"})
        observed = store.get_object(key)
        if sha256(observed).hexdigest() != checksum or parquet_row_count(observed) != 1:
            raise ValueError("V6_DAILY_PAYLOAD_HASH_OR_COUNT")
        sources = {item["source"]: {"licence": item["licence"], "url": item["url"]}
                   for item in match["final"]["evidence"]}
        manifest = dict(version=1, key=key, sha256=checksum, row_count=1, sources=sources,
                        archive_time=now.astimezone(timezone.utc).isoformat(),
                        coverage=sorted(k for k, value in expected.items() if value is not None))
        manifest_bytes = encode(manifest).encode()
        put_once(store, marker, manifest_bytes, "application/json", {"sha256": sha256(manifest_bytes).hexdigest()})
    _, manifest, manifest_hash = check_payload(store, marker, expected_row=expected)
    return dict(manifest_key=marker, manifest_sha256=manifest_hash, sha256=manifest["sha256"],
                archived_at=manifest["archive_time"], readback_at=now.isoformat(), row_count=manifest["row_count"])


def project(row, manifest):
    if pair([row["home_score"], row["away_score"]]) is None:
        raise ValueError("V6_DAILY_SCORE")
    evidence = json.loads(row["field_evidence_json"])
    providers = {entry["source"] for entry in evidence}
    if len(evidence) != 2 or providers not in ({"bzzoiro", "openligadb"}, {"bzzoiro", "openfootball"}):
        raise ValueError("V6_DAILY_EVIDENCE")
    for item in evidence:
        if item["source"] == "openfootball" and (
            item.get("precision") != "CALENDAR_DATE" or item.get("source_date") != row["date"]
            or item["licence"] != "CC0-1.0" or not SHA.fullmatch(item.get("raw_sha256", ""))
        ):
            raise ValueError("V6_DAILY_CC0_EVIDENCE")
        if (pair(item["score"]) != pair([row["home_score"], row["away_score"]])
                or item["licence"] != manifest["sources"][item["source"]]["licence"]):
            raise ValueError("V6_DAILY_EVIDENCE")
    date.fromisoformat(row["date"])
    datetime.fromisoformat(row["verified_at"])
    result = {key: row[key] for key in ("date", "league", "season", "home_team", "away_team",
                                        "home_score", "away_score", "field_evidence_json")}
    result.update(score_source="V6_DAILY_VERIFIED", technical_licence=manifest["sources"]["bzzoiro"]["licence"])
    for side in ("home", "away"):
        team = row[f"{side}_team"]
        provider_id = resolve_verified_team_id(row["league"], team)
        result[f"{side}_identity"] = json.dumps(["bzzoiro", provider_id] if provider_id is not None else ["name", norm(team)])
        for field in ("corners", "yellow_cards", "red_cards"):
            result[f"{side}_{field}"] = row.get(f"{side}_{field}")
    return result


def publish_quarantine(store, match):
    # Immutable tombstone for a previously archived match with a later conflict.
    key = partition(match) + "quarantine.json"
    body = encode({"match_id": match["id"], "manifest_sha256": match["archive"]["manifest_sha256"]}).encode()
    checksum = sha256(body).hexdigest()
    put_once(store, key, body, "application/json", {"sha256": checksum})
    if sha256(store.get_object(key)).hexdigest() != checksum:
        raise ValueError("V6_DAILY_QUARANTINE_READBACK")
    return key


def read_daily(store, *, limit=5000, errors=None):
    # Production's ArchiveStore caps ordinary prefix listings to one S3 page.
    entries = (store.list_daily_objects(PREFIX, limit) if hasattr(store, "list_daily_objects")
               else store.list_objects(PREFIX))
    markers = sorted(entry.key for entry in entries if entry.key.endswith("/manifest.json"))
    if len(markers) > limit:
        raise ValueError("V6_DAILY_MANIFEST_LIMIT")
    held = {entry.key.removesuffix("quarantine.json") for entry in entries
            if entry.key.endswith("/quarantine.json")}
    for key in markers:
        if key.removesuffix("manifest.json") in held:
            if errors is not None:
                errors["quarantined"] += 1
            continue
        try:
            row, manifest, _ = check_payload(store, key)
            yield project(row, manifest)
        except (ValueError, KeyError, TypeError, OSError, BotoCoreError, ClientError) as exc:
            if errors is None:
                raise
            errors[type(exc).__name__] += 1
