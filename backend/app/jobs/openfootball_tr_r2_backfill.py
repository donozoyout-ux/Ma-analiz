"""One-day Turkish Süper Lig source-only R2 Parquet pilot (no canonical FINAL claims).

Never write canonical matches/ or results/ for data with unqualified HH:MM.
Only immutable source_matches/ and source_results/ with verified SHA-256 readback.
This command never uses Goaloo, writes SQL, deletes rows or collects odds.
"""
from __future__ import annotations

import argparse
from datetime import date
import json

from app.core.config import get_settings
from app.providers.openfootball_tr import (
    LEAGUE_ID, SEASON, SOURCE_URL, SOURCE_COMMIT, SOURCE_LICENSE,
    fetch_source, parse_day, source_summary,
)
from app.storage.archive import archive_partition
from app.storage.r2 import R2ObjectStore

PILOT_DAY = date(2024, 8, 9)
APPROVAL = "TR1_CC0_SOURCE_ONLY_2024_08_09"
DATASETS = ("source_matches", "source_results")


class TrArchiveBlocked(ValueError):
    pass


def target_key(dataset: str, day: date = PILOT_DAY) -> str:
    if dataset not in DATASETS or day != PILOT_DAY:
        raise TrArchiveBlocked("TR_UNREVIEWED_ARCHIVE_SCOPE")
    return f"{dataset}/season={SEASON}/league={LEAGUE_ID}/date={day.isoformat()}.parquet"


def source_partitions(rows: list[dict], *, day: date = PILOT_DAY) -> tuple[list[dict], list[dict]]:
    if day != PILOT_DAY or not rows:
        raise TrArchiveBlocked("TR_PILOT_DAY_WITH_REAL_SOURCE_MATCHES_REQUIRED")
    matches, results, seen = [], [], set()
    for r in rows:
        if r.get("league_id") != LEAGUE_ID or r.get("season") != SEASON or r.get("source_date") != day.isoformat():
            raise TrArchiveBlocked("TR_LEAGUE_SEASON_DATE_MISMATCH")
        if r.get("source_url") != SOURCE_URL or r.get("source_snapshot_commit") != SOURCE_COMMIT or r.get("licence") != SOURCE_LICENSE:
            raise TrArchiveBlocked("TR_SOURCE_PROVENANCE_MISMATCH")
        if r.get("start_time_utc") is not None or r.get("final_confirmed") or r.get("utc_kickoff_verified"):
            raise TrArchiveBlocked("TR_UNVERIFIED_UTC_OR_FINAL_STATUS")
        fid = r.get("source_fingerprint")
        if not isinstance(fid, str) or len(fid) != 64 or fid in seen:
            raise TrArchiveBlocked("TR_DUPLICATE_OR_INVALID_SOURCE_FINGERPRINT")
        seen.add(fid)
        common = {
            "source": "openfootball",
            "source_fingerprint": fid,
            "league_id": LEAGUE_ID,
            "season": SEASON,
            "source_date": day.isoformat(),
            "source_time_raw": r.get("source_time_raw"),
            "start_time_utc": None,
            "home_team": r["home_team"],
            "away_team": r["away_team"],
            "source_url": SOURCE_URL,
            "source_snapshot_commit": SOURCE_COMMIT,
            "licence": SOURCE_LICENSE,
            "final_confirmed": False,
        }
        matches.append({
            **common, "source_status": r["source_status"],
            "utc_kickoff_verified": False,
        })
        ft = r.get("source_score_ft")
        if ft is not None:
            if not isinstance(ft, list) or len(ft) != 2 or any(
                not isinstance(v, int) or isinstance(v, bool) or v < 0 for v in ft
            ):
                raise TrArchiveBlocked("TR_SOURCE_SCORE_INVALID")
            results.append({
                **common,
                "home_score_reported": ft[0],
                "away_score_reported": ft[1],
                "result_status": "SOURCE_FT_SCORE_UNVERIFIED",
            })
    matches.sort(key=lambda r: r["source_fingerprint"])
    results.sort(key=lambda r: r["source_fingerprint"])
    return matches, results


def plan(rows: list[dict]) -> dict:
    matches, results = source_partitions(rows)
    return {
        "status": "DRY_RUN",
        "league": LEAGUE_ID, "season": SEASON,
        "date": PILOT_DAY.isoformat(),
        "source_url": SOURCE_URL, "licence": SOURCE_LICENSE,
        "matches_found": len(matches), "source_scores_found": len(results),
        "r2_files_written": 0, "r2_files_reused": 0,
        "utc_kickoff_verified": 0, "independent_finals_verified": 0,
        "live_upload": "NOT_RUN",
        "target_keys": [target_key(d) for d in DATASETS if d == "source_matches" or results],
    }


def archive_one_day(rows: list[dict], *, store) -> dict:
    matches, results = source_partitions(rows)
    output = {
        "status": "SOURCE_ARCHIVE_VERIFIED", "league": LEAGUE_ID,
        "season": SEASON, "date": PILOT_DAY.isoformat(),
        "matches_found": len(matches), "source_scores_found": len(results),
        "r2_files_written": 0, "r2_files_reused": 0,
        "source_rows_archived": 0, "verified_r2_keys": [],
        "canonical_matches_written": 0, "canonical_results_written": 0,
        "utc_kickoff_verified": 0, "independent_finals_verified": 0,
        "sha256_status": "NOT_RUN", "live_upload": "NOT_RUN",
    }
    for dataset, payload in (("source_matches", matches), ("source_results", results)):
        if not payload:
            continue
        key = target_key(dataset)
        already_exists = store.head_object(key) is not None
        receipt = archive_partition(
            store, dataset=dataset, season=SEASON, league=LEAGUE_ID,
            day=PILOT_DAY, rows=payload, retries=2,
        )
        if receipt.key != key or receipt.row_count != len(payload):
            raise RuntimeError("TR_SOURCE_ARCHIVE_RECEIPT_MISMATCH")
        output["verified_r2_keys"].append({
            "key": key, "rows": receipt.row_count,
            "bytes": receipt.size, "sha256": receipt.checksum,
        })
        output["r2_files_reused" if already_exists else "r2_files_written"] += 1
        output["source_rows_archived"] += receipt.row_count
    output["sha256_status"] = "VERIFIED_READBACK"
    output["live_upload"] = "SOURCE_ONLY_VERIFIED"
    return output


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat, default=PILOT_DAY)
    parser.add_argument("--league", default=LEAGUE_ID)
    parser.add_argument("--season", default=SEASON)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--approval", default="")
    args = parser.parse_args(argv)
    if args.date != PILOT_DAY or args.league != LEAGUE_ID or args.season != SEASON:
        print(json.dumps({"status": "BLOCKED", "error_code": "TR_UNREVIEWED_SCOPE", "live_upload": "NOT_RUN"}))
        return 2
    if args.dry_run == args.live or (args.live and args.approval != APPROVAL):
        print(json.dumps({"status": "BLOCKED", "error_code": "TR_EXPLICIT_MODE_OR_APPROVAL_REQUIRED", "live_upload": "NOT_RUN"}))
        return 2
    try:
        raw = fetch_source(SEASON)
        source = source_summary(raw)
        rows = parse_day(raw, PILOT_DAY)
        dry = plan(rows)
    except Exception as exc:
        print(json.dumps({"status": "SOURCE_BLOCKED", "error_code": type(exc).__name__, "live_upload": "NOT_RUN"}))
        return 1
    if args.dry_run:
        print(json.dumps({"source_season_summary": source, "pilot": dry}, sort_keys=True))
        return 0
    settings = get_settings()
    if settings.r2_configuration_issues:
        print(json.dumps({"status": "BLOCKED", "error_code": "R2_NOT_CONFIGURED",
                          "missing_or_invalid": list(settings.r2_configuration_issues), "live_upload": "NOT_RUN"}))
        return 1
    try:
        report = archive_one_day(rows, store=R2ObjectStore(settings=settings))
        print(json.dumps(report, sort_keys=True))
        return 0
    except Exception as exc:
        print(json.dumps({"status": "BLOCKED_OR_PARTIAL", "error_code": type(exc).__name__,
                          "live_upload": "NOT_VERIFIED", "target_keys": dry["target_keys"]}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
