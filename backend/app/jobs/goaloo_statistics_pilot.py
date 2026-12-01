"""V3.9 Goaloo corner/card statistics archive pilot (read-only, synthetic archive).

Audits Bundesliga (Goaloo ID 8) matches for one Istanbul day, cross-references
each fixture with OpenLigaDB as a second source, normalises corner/card
statistics per team, and verifies idempotent Parquet archiving against an
isolated in-memory object store. No production SQL/R2 write, no deploy, no
cron, no odds fetching (Goaloo /ajax/ stays robots-blocked).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from typing import Any

from app.providers.goaloo import GoalooProvider
from app.providers.goaloo_match_identity import _team
from app.providers.openligadb import OpenLigaDBProvider
from app.storage.r2 import InMemoryObjectStore, ObjectInfo, parquet_bytes, parquet_row_count, parquet_rows

DATASET = "goaloo-statistics"
SEASON = "2026-2027"
LEAGUE = "de.bl1"
DAY_ISTANBUL = date(2026, 11, 28)
MAX_MATCHES = 5
KICKOFF_DELTA_SECONDS = 1800

CARD_STATS = ("Yellow Cards", "Red Cards", "Corner Kicks")


@dataclass(frozen=True)
class StatCell:
    home: int | None
    away: int | None


def _stat_cell(stats: list[dict], name: str) -> StatCell:
    for row in stats or []:
        if row.get("name") == name:
            return StatCell(home=row.get("home_value"), away=row.get("away_value"))
    return StatCell(home=None, away=None)


def _day_match_decisions(goaloo_matches: list[dict], openliga_matches: list[dict]) -> dict[str, dict]:
    """Fail-closed one-to-one day-scoped match: reviewed aliases, exact home/away,
    UTC kickoff within 30 minutes, no competing candidate."""
    open_candidates = []
    for m in openliga_matches or []:
        kickoff = m.get("start_time")
        home = _team(m.get("home_team", ""))
        away = _team(m.get("away_team", ""))
        if (isinstance(kickoff, datetime) and kickoff.tzinfo is not None
                and kickoff.utcoffset() is not None and home and away and home != away
                and m.get("provider_match_id") is not None):
            open_candidates.append((str(m["provider_match_id"]), kickoff.astimezone(timezone.utc), home, away))

    decisions: dict[str, dict] = {}
    for match in goaloo_matches:
        mid = match["provider_match_id"]
        kickoff = match.get("start_time")
        home = _team(match.get("home_team", ""))
        away = _team(match.get("away_team", ""))
        if (not isinstance(kickoff, datetime) or kickoff.tzinfo is None
                or kickoff.utcoffset() is None or not home or not away or home == away):
            decisions[mid] = {"openligadb_id": None, "status": "NO_MATCH",
                              "reason": "UNKNOWN_TEAM_OR_TIME", "kickoff_delta_seconds": None}
            continue
        kickoff = kickoff.astimezone(timezone.utc)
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
    return decisions


def _manifest_key(key: str) -> str:
    return f"{key.rsplit('.', 1)[0]}.manifest.json"


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def archive_rows(store: InMemoryObjectStore, key: str, rows: list[dict], observed_at: str) -> dict:
    """Idempotent Parquet archive + manifest; never overwrites a differing object."""
    if not rows:
        raise ValueError("Refusing to archive an empty partition")
    payload = parquet_bytes(rows)
    checksum = _sha256(payload)
    row_count = len(rows)

    existing = store.head_object(key)
    if existing is not None:
        current = store.get_object(key)
        if (existing.size == len(payload)
                and _sha256(current) == checksum
                and parquet_row_count(current) == row_count):
            return {
                "key": key, "status": "IDEMPOTENT_REUSED",
                "row_count": row_count, "size": len(payload), "sha256": checksum,
                "overwritten": False,
            }
        raise RuntimeError("Conflicting archive object exists; refusing to overwrite")

    store.put_object(key, payload, content_type="application/vnd.apache.parquet",
                     metadata={"sha256": checksum, "row-count": str(row_count), "archive-key": key})

    info = store.head_object(key)
    actual = store.get_object(key)
    if _sha256(actual) != checksum or parquet_row_count(actual) != row_count or info.size != len(payload):
        raise IOError("Parquet object verification failed")

    manifest = {
        "dataset": DATASET, "season": SEASON, "league": LEAGUE, "date": DAY_ISTANBUL.isoformat(),
        "archive_key": key, "row_count": row_count, "size": len(payload), "sha256": checksum,
        "observed_at": observed_at, "source": "goaloo",
        "source_policy": "ROBOTS_GATED_READ_ONLY_PROBE",
        "redistribution_permission": "NOT_VERIFIED",
        "odds_status": "BLOCKED_BY_ROBOTS_AJAX",
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    manifest_bytes = json.dumps(manifest, ensure_ascii=True, sort_keys=True).encode("utf-8")
    store.put_object(_manifest_key(key), manifest_bytes, content_type="application/json",
                     metadata={"sha256": _sha256(manifest_bytes)})
    return {
        "key": key, "status": "ARCHIVED", "row_count": row_count, "size": len(payload),
        "sha256": checksum, "overwritten": True,
    }


def _normalize_match_rows(matches: list[dict], statistics_map: dict[str, list[dict]],
                          decisions: dict[str, Any], observed_at: str) -> list[dict]:
    rows = []
    for match in matches:
        mid = match["provider_match_id"]
        decision = decisions.get(mid)
        stats = statistics_map.get(mid, [])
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
            "corner_kicks_home": _stat_cell(stats, "Corner Kicks").home,
            "corner_kicks_away": _stat_cell(stats, "Corner Kicks").away,
            "yellow_cards_home": _stat_cell(stats, "Yellow Cards").home,
            "yellow_cards_away": _stat_cell(stats, "Yellow Cards").away,
            "red_cards_home": _stat_cell(stats, "Red Cards").home,
            "red_cards_away": _stat_cell(stats, "Red Cards").away,
            "source": "goaloo",
            "source_url": match["source_url"],
            "observed_at": observed_at,
            "observation_permission": "ROBOTS_GATED_READ_ONLY_PROBE",
            "licence": "NOT_VERIFIED",
            "odds_status": "BLOCKED_BY_ROBOTS_AJAX",
        })
    return rows


def run() -> dict:
    report: dict[str, Any] = {
        "pilot": "v3.9-goaloo-statistics-pilot",
        "strategy": "WEB_SCRAPING_FIRST_READ_ONLY",
        "scope": {"league": "8", "season": SEASON, "date": DAY_ISTANBUL.isoformat(),
                  "timezone": "Europe/Istanbul", "max_matches": MAX_MATCHES},
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "writes": False, "sql": "NOT_USED", "r2": "IN_MEMORY_SYNTHETIC_ONLY",
        "paid_fallback": False, "odds_blocked": True,
        "requests": [], "matches": [], "match_count": 0,
        "cross_source": {"provider": "openligadb", "attempted": False, "ok": False,
                         "matched": 0, "needs_review": 0, "no_match": 0, "detail": []},
        "archive": {"attempted": False, "key": None, "status": None,
                    "row_count": 0, "sha256": None, "idempotent": False,
                    "conflict_guarded": False, "manifest": None},
        "blocked_reasons": [],
    }

    observed_at = report["observed_at"]
    client_owner = None
    goaloo = GoalooProvider(league_ids=("8",), season_ids=(SEASON,), requests_per_minute=6)
    openliga = OpenLigaDBProvider(requests_per_minute=1)
    store = InMemoryObjectStore()
    archive_key = (f"{DATASET}/season={SEASON}/league={LEAGUE}/date={DAY_ISTANBUL.isoformat()}.parquet")

    try:
        matches = goaloo.get_matches_on_day(DAY_ISTANBUL, "8", SEASON)
        report["match_count"] = len(matches)
        schedule_source_url = (f"{goaloo.base_url}/jsData/matchResult/json/{SEASON}/s8_en.json")
        selected = []
        for match in matches[:MAX_MATCHES]:
            selected.append({**match, "source_url": match.get("source_url") or schedule_source_url})

        # Second-source cross-reference (OpenLigaDB). One bounded season request for the day.
        try:
            openliga_matches = openliga.get_matches(DAY_ISTANBUL)
            report["cross_source"]["attempted"] = True
            report["cross_source"]["ok"] = True
            report["cross_source"]["fetched"] = len(openliga_matches)
            dec_list = _day_match_decisions(selected, openliga_matches)
            dec_by_id = {mid: d for mid, d in dec_list.items()}
            report["cross_source"]["detail"] = [
                {"goaloo_id": mid, "openligadb_id": d["openligadb_id"], "status": d["status"],
                 "reason": d["reason"]}
                for mid, d in dec_list.items()
            ]
            counts = {}
            for d in dec_list.values():
                counts[d["status"]] = counts.get(d["status"], 0) + 1
            report["cross_source"]["matched"] = counts.get("MATCHED", 0)
            report["cross_source"]["needs_review"] = counts.get("NEEDS_REVIEW", 0)
            report["cross_source"]["no_match"] = counts.get("NO_MATCH", 0)
        except Exception as exc:  # OpenLigaDB unreachable -> degrade, do not fabricate
            report["cross_source"]["error"] = type(exc).__name__
            report["blocked_reasons"].append("OPENLIGADB_CROSS_SOURCE_UNVERIFIED")
            dec_by_id = {}

        statistics_map: dict[str, list[dict]] = {}
        for match in selected:
            mid = match["provider_match_id"]
            try:
                stats = goaloo.get_statistics(mid)
                statistics_map[mid] = stats
            except Exception as exc:
                report["blocked_reasons"].append(f"STATISTICS_BLOCKED:{mid}:{type(exc).__name__}")
                statistics_map[mid] = []

        ambiguous = any((dec_by_id.get(m["provider_match_id"]) or {}).get("status") in {"NEEDS_REVIEW", "NO_MATCH"}
                        for m in selected if m["provider_match_id"] in dec_by_id)
        archive_blocked = ambiguous or not report["cross_source"]["ok"]

        rows = _normalize_match_rows(selected, statistics_map, dec_by_id, observed_at)

        archive_ready = bool(rows) and not archive_blocked
        report["archive"]["attempted"] = archive_ready
        if archive_ready:
            receipt = archive_rows(store, archive_key, rows, observed_at)
            report["archive"].update(receipt)
            report["archive"]["status"] = "VERIFIED"
            report["archive"]["idempotent"] = True
            # Idempotency: re-archive identical rows must reuse, not duplicate.
            second = archive_rows(store, archive_key, rows, observed_at)
            report["archive"]["idempotent_reused"] = (second["status"] == "IDEMPOTENT_REUSED"
                                                      and second["overwritten"] is False)
            # Conflict guard: different rows for same key must raise.
            conflict_raised = False
            try:
                archive_rows(store, archive_key, [dict(rows[0], red_cards_home=999)], observed_at)
            except RuntimeError:
                conflict_raised = True
            report["archive"]["conflict_guarded"] = conflict_raised
            report["archive"]["manifest"] = json.loads(
                store.get_object(_manifest_key(archive_key)).decode("utf-8"))
        else:
            report["archive"]["status"] = "BLOCKED"
            report["archive"]["reason"] = "AMBIGUOUS_MATCH_OR_CROSS_SOURCE_UNVERIFIED" if ambiguous \
                else "NO_ROWS_OR_CROSS_SOURCE_UNVERIFIED"

        for match in selected:
            mid = match["provider_match_id"]
            decision = dec_by_id.get(mid)
            stats = statistics_map.get(mid, [])
            report["matches"].append({
                "goaloo_id": mid,
                "home_team": match["home_team"], "away_team": match["away_team"],
                "start_time_utc": match["start_time"].isoformat(),
                "score": match.get("source_score"),
                "status": match["status"],
                "openligadb_id": decision["openligadb_id"] if decision else None,
                "matching_status": decision["status"] if decision else "NO_DECISION",
                "matching_reason": decision["reason"] if decision else "NO_DECISION",
                "corner_kicks": {"home": _stat_cell(stats, "Corner Kicks").home,
                                 "away": _stat_cell(stats, "Corner Kicks").away},
                "yellow_cards": {"home": _stat_cell(stats, "Yellow Cards").home,
                                 "away": _stat_cell(stats, "Yellow Cards").away},
                "red_cards": {"home": _stat_cell(stats, "Red Cards").home,
                              "away": _stat_cell(stats, "Red Cards").away},
                "odds_status": "BLOCKED_BY_ROBOTS_AJAX",
                "fields": {
                    "fixture": "PASS",
                    "score": "PASS" if match.get("source_score") else "SOURCE_EMPTY",
                    "corners": "PASS" if _stat_cell(stats, "Corner Kicks").home is not None else "SOURCE_EMPTY",
                    "yellow_cards": "PASS" if _stat_cell(stats, "Yellow Cards").home is not None else "SOURCE_EMPTY",
                    "red_cards": "PASS" if _stat_cell(stats, "Red Cards").home is not None else "SOURCE_EMPTY",
                    "odds": "BLOCKED",
                },
            })
    finally:
        goaloo.close()
        openliga.close()

    report["archive"]["object_count"] = len(store.list_objects())
    return report


def main() -> int:
    report = run()
    print(json.dumps(report, ensure_ascii=True, default=str, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
