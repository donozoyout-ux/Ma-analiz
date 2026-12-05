"""Verify the independent archived score against its pinned source declaration."""
from hashlib import sha256
import json

import httpx

from app.jobs.es_en_season_r2 import DownloadBudget, download, parse_season
from app.jobs.european_league_r2 import source_versions
from app.providers.result_sources import score, utc


def fetch_pinned(source):
    with httpx.Client(trust_env=False) as client:
        return download(source, client, DownloadBudget(remaining_attempts=1), timeout_seconds=6)


def verify_independent_final(row, *, kickoff, checked_at, primary_score, fetch=fetch_pinned):
    """A normalized FINISHED label and score.ft alone do not prove explicit FINAL."""
    proof = row["archive_receipt"]
    pins = source_versions(row["league"], row["season"])
    pin = next((pin for pin in pins if (pin.provider, pin.url, pin.revision, pin.licence, pin.licence_url)
                == ("openfootball", proof["source_url"], proof["revision"], proof["licence"], proof["licence_url"])
                and pin.licence == "CC0-1.0"), None)
    observed = utc(proof.get("observed_at"))
    if pin is None or observed is None or not kickoff < observed <= checked_at:
        raise ValueError("INDEPENDENT_SOURCE_OR_TIME_UNVERIFIED")
    body = fetch(pin)
    checksum = sha256(body).hexdigest()
    if checksum != proof["raw_sha256"]:
        raise ValueError("INDEPENDENT_SOURCE_SHA256_MISMATCH")
    matches = json.loads(body)["matches"]
    if not isinstance(matches, list):
        raise ValueError("INDEPENDENT_SOURCE_SCHEMA_INVALID")
    identity_fields = ("id", "source_match_id", "date", "home_team_id", "away_team_id")
    fingerprint = tuple(row[field] for field in identity_fields)
    candidates = []
    for raw in matches:
        if raw.get("date") != row["date"]:
            continue
        normalized, = parse_season(pin, json.dumps({"matches": [raw]}).encode("utf-8"))
        if tuple(normalized[field] for field in identity_fields) == fingerprint:
            candidates.append(raw)
    if len(candidates) != 1:
        raise ValueError("INDEPENDENT_MATCH_IDENTITY_UNVERIFIED")
    raw = candidates[0]
    peer_kickoff = utc(raw.get("utcDate"))
    final_marker = raw.get("matchIsFinished")
    if peer_kickoff != kickoff or final_marker is not True:
        raise ValueError("INDEPENDENT_EXPLICIT_FINAL_OR_KICKOFF_MISSING")
    ft = (raw.get("score") or {}).get("ft")
    if not isinstance(ft, list) or len(ft) != 2 or score(*ft) is None:
        raise ValueError("INDEPENDENT_FINAL_SCORE_MISSING")
    if ft != row["regulation"]:
        raise ValueError("INDEPENDENT_ARCHIVE_SCORE_MISMATCH")
    if ft != list(primary_score):
        raise ValueError("FINAL_SCORE_CONFLICT")
    return {"provider": "openfootball", "source_match_id": row["source_match_id"],
            "kickoff": peer_kickoff.isoformat(), "finished": True, "score": ft,
            "observed_at": observed.isoformat(), "source_sha256": checksum,
            "licence": pin.licence, "licence_url": pin.licence_url, "revision": pin.revision}
