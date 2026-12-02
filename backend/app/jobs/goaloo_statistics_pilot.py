"""Offline V3.9 Goaloo corner/card matching and synthetic archive pilot."""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from app.providers.goaloo_match_identity import _team
from app.storage.r2 import InMemoryObjectStore, parquet_bytes, parquet_row_count

DATASET = "goaloo-statistics"
SEASON = "2026-2027"
LEAGUE = "de.bl1"
DAY_ISTANBUL = date(2026, 11, 28)
MAX_MATCHES = 5
KICKOFF_DELTA_SECONDS = 1800

@dataclass(frozen=True)
class StatCell:
    home: int | None
    away: int | None


def _stat_cell(stats: list[dict], name: str) -> StatCell:
    rows = [row for row in stats if row.get("name") == name]
    if len(rows) != 1:
        return StatCell(home=None, away=None)
    home, away = rows[0].get("home_value"), rows[0].get("away_value")
    return StatCell(home=home if type(home) is int and home >= 0 else None,
                    away=away if type(away) is int and away >= 0 else None)


def _day_match_decisions(goaloo_matches: list[dict], openliga_matches: list[dict]) -> dict[str, dict]:
    """Fail-closed one-to-one day-scoped match: reviewed aliases, exact home/away,
    UTC kickoff within 30 minutes, no competing candidate."""
    open_candidates = []
    for m in openliga_matches or []:
        kickoff = m.get("start_time")
        home = _team(m.get("home_team", ""))
        away = _team(m.get("away_team", ""))
        if isinstance(kickoff, datetime) and kickoff.utcoffset() is not None and home and away and home != away and m.get("provider_match_id") is not None:
            open_candidates.append((str(m["provider_match_id"]), kickoff, home, away))

    if len(goaloo_matches) > MAX_MATCHES:
        raise ValueError("GOALOO_PILOT_SCOPE_OVERFLOW")
    source_counts = Counter(match["provider_match_id"] for match in goaloo_matches)
    decisions: dict[str, dict] = {}
    for match in goaloo_matches:
        mid = match["provider_match_id"]
        kickoff = match.get("start_time")
        home = _team(match.get("home_team", ""))
        away = _team(match.get("away_team", ""))
        if source_counts[mid] != 1:
            decisions[mid] = {"openligadb_id": None, "status": "NEEDS_REVIEW",
                              "reason": "DUPLICATE_SOURCE_ID", "kickoff_delta_seconds": None}
            continue
        if (not isinstance(kickoff, datetime) or kickoff.utcoffset() is None
                or not home or not away or home == away):
            decisions[mid] = {"openligadb_id": None, "status": "NO_MATCH",
                              "reason": "UNKNOWN_TEAM_OR_TIME", "kickoff_delta_seconds": None}
            continue
        candidates = [(oid, abs(int((kickoff - at).total_seconds())))
                      for oid, at, h, a in open_candidates
                      if h == home and a == away and abs((kickoff - at).total_seconds()) <= KICKOFF_DELTA_SECONDS]
        if len(candidates) == 1:
            oid, delta = candidates[0]
            decisions[mid] = {"openligadb_id": oid, "status": "MATCHED",
                              "reason": "EXACT_TEAMS_AND_TIME", "kickoff_delta_seconds": delta}
        elif len(candidates) > 1:
            decisions[mid] = {"openligadb_id": None, "status": "NEEDS_REVIEW",
                              "reason": "DUPLICATE_TARGET", "kickoff_delta_seconds": None,
                              "candidate_count": len(candidates)}
        else:
            decisions[mid] = {"openligadb_id": None, "status": "NO_MATCH",
                              "reason": "NO_UNIQUE_EXACT_MATCH", "kickoff_delta_seconds": None}
    target_counts = Counter(row["openligadb_id"] for row in decisions.values() if row["status"] == "MATCHED")
    for row in decisions.values():
        if target_counts[row["openligadb_id"]] > 1:
            row.update(openligadb_id=None, status="NEEDS_REVIEW", reason="DUPLICATE_TARGET",
                       kickoff_delta_seconds=None)
    return decisions


def _manifest_key(key: str) -> str:
    return f"{key.rsplit('.', 1)[0]}.manifest.json"


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def archive_rows(store: InMemoryObjectStore, key: str, rows: list[dict], observed_at: str) -> dict:
    """Idempotent Parquet archive + manifest; never overwrites a differing object."""
    if type(store) is not InMemoryObjectStore:
        raise ValueError("SYNTHETIC_IN_MEMORY_STORE_REQUIRED")
    if not rows:
        raise ValueError("Refusing to archive an empty partition")
    payload = parquet_bytes(rows)
    checksum = _sha256(payload)
    row_count = len(rows)
    metadata = {"sha256": checksum, "row-count": str(row_count), "archive-key": key}
    manifest = {
        "dataset": DATASET, "season": SEASON, "league": LEAGUE, "date": DAY_ISTANBUL.isoformat(),
        "archive_key": key, "row_count": row_count, "size": len(payload), "sha256": checksum,
        "observed_at": observed_at, "source": "synthetic",
        "redistribution_permission": "NOT_VERIFIED", "odds_status": "BLOCKED_BY_ROBOTS_AJAX",
    }
    manifest_bytes = json.dumps(manifest, ensure_ascii=True, sort_keys=True).encode("utf-8")
    manifest_key = _manifest_key(key)
    manifest_sha = _sha256(manifest_bytes)
    existing = store.head_object(key)
    existing_manifest = store.head_object(manifest_key)
    reused = existing is not None or existing_manifest is not None
    if reused and (existing is None or existing_manifest is None):
        raise RuntimeError("Incomplete archive receipt")
    if not reused:
        store.put_object_if_absent(key, payload, content_type="application/vnd.apache.parquet", metadata=metadata)
        store.put_object_if_absent(manifest_key, manifest_bytes, content_type="application/json",
                                   metadata={"sha256": manifest_sha})

    info = store.head_object(key)
    receipt = store.head_object(manifest_key)
    actual = store.get_object(key)
    stored_manifest = store.get_object(manifest_key)
    if (info is None or receipt is None or info.size != len(payload) or info.metadata != metadata
            or _sha256(actual) != checksum or parquet_row_count(actual) != row_count
            or receipt.size != len(manifest_bytes) or (receipt.metadata or {}).get("sha256") != manifest_sha
            or _sha256(stored_manifest) != manifest_sha):
        raise RuntimeError("Conflicting archive object exists or readback failed")
    return {"key": key, "status": "IDEMPOTENT_REUSED" if reused else "ARCHIVED",
            "row_count": row_count, "size": len(payload), "sha256": checksum, "overwritten": False}


def _normalize_match_rows(matches: list[dict], statistics_map: dict[str, list[dict]],
                          decisions: dict[str, Any], observed_at: str) -> list[dict]:
    rows = []
    for match in matches:
        mid = match["provider_match_id"]
        decision = decisions.get(mid)
        stats = statistics_map.get(mid, [])
        corners = _stat_cell(stats, "Corner Kicks")
        yellow = _stat_cell(stats, "Yellow Cards")
        red = _stat_cell(stats, "Red Cards")
        rows.append({
            "provider": "goaloo",
            "provider_match_id": mid,
            "league_id": match["league_id"],
            "league_name": match["league_name"],
            "season": match["season"],
            "season_year": int(match["season"][:4]),
            "home_team": match["home_team"],
            "away_team": match["away_team"],
            "start_time": match["start_time"].isoformat(),
            "match_date": DAY_ISTANBUL.isoformat(),
            "status": match["status"],
            "score": list(match.get("source_score", "-").split("-")) if match.get("source_score") else None,
            "openligadb_match_id": decision["openligadb_id"] if decision else None,
            "matching_status": decision["status"] if decision else "NO_MATCH",
            "matching_reason": decision["reason"] if decision else "NO_DECISION",
            "kickoff_delta_seconds": decision.get("kickoff_delta_seconds") if decision else None,
            "corner_kicks_home": corners.home,
            "corner_kicks_away": corners.away,
            "yellow_cards_home": yellow.home,
            "yellow_cards_away": yellow.away,
            "red_cards_home": red.home,
            "red_cards_away": red.away,
            "source": "goaloo",
            "source_url": match["source_url"],
            "observed_at": observed_at,
            "observation_permission": "ROBOTS_GATED_READ_ONLY_PROBE",
            "licence": "NOT_VERIFIED",
            "odds_status": "BLOCKED_BY_ROBOTS_AJAX",
        })
    return rows


def main() -> int:
    print(json.dumps({"status": "BLOCKED", "reason": "GOALOO_SOURCE_PERMISSION_NOT_VERIFIED",
                      "odds_status": "BLOCKED_BY_ROBOTS_AJAX", "network_requests": 0}))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
