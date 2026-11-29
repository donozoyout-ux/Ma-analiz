"""Guarded seven-match-day Turkish Super Lig 2025-26 source-only R2 backfill.

Immutable Parquet only; no SQL, odds, timezone inference, canonical FINAL or deletion.
The pinned 342-fixture/338-score CC0 snapshot is validated before any write.
"""
from __future__ import annotations

import argparse
from datetime import date
import json
import os
import sys

from app.core.config import get_settings
from app.providers import openfootball_tr_2025 as tr
from app.storage.archive import archive_partition
from app.storage.r2 import R2ObjectStore

APPROVAL = "TR1_2025_26_PARTIAL_SOURCE_ONLY_BATCH_V1"
MAX_DAYS = 7
EXPECTED_FIXTURES = 306
EXPECTED_SCORES = 90
EXPECTED_DAYS = 78


def validate_and_plan(payload: dict, start_index: int, batch_size: int) -> tuple[list[tuple[date, list[dict]]], dict]:
    if not 0 <= start_index < EXPECTED_DAYS or not 1 <= batch_size <= MAX_DAYS:
        raise ValueError("TR_BATCH_SCOPE_INVALID")
    summary = tr.source_summary(payload)
    if (summary["fixtures"], summary["source_ft_score_rows"], summary["source_days"]) != (
        EXPECTED_FIXTURES, EXPECTED_SCORES, EXPECTED_DAYS
    ):
        raise ValueError("TR_SOURCE_SNAPSHOT_COUNT_CHANGED")
    dates = sorted({date.fromisoformat(m["date"]) for m in payload["matches"]})
    if len(dates) != EXPECTED_DAYS:
        raise ValueError("TR_SOURCE_DATE_COUNT_INVALID")
    # Verify EVERY source day and fingerprint before touching any R2 object.
    all_days, seen = [], set()
    for day in dates:
        rows = tr.parse_day(payload, day)
        for r in rows:
            if r["source_fingerprint"] in seen:
                raise ValueError("TR_DUPLICATE_SEASON_FINGERPRINT")
            seen.add(r["source_fingerprint"])
        all_days.append((day, rows))
    if sum(len(rows) for _, rows in all_days) != EXPECTED_FIXTURES:
        raise ValueError("TR_SOURCE_TOTAL_MISMATCH")
    selected = all_days[start_index:start_index + batch_size]
    plan = {
        "status": "DRY_RUN", "league": tr.LEAGUE_ID, "season": tr.SEASON,
        "source_snapshot_commit": tr.SOURCE_COMMIT, "licence": tr.SOURCE_LICENSE,
        "start_index": start_index, "batch_size": batch_size,
        "selected_days": [day.isoformat() for day, _ in selected],
        "matches_found": sum(len(rows) for _, rows in selected),
        "source_scores_found": sum(sum(r["source_score_ft"] is not None for r in rows) for _, rows in selected),
        "total_source_days": EXPECTED_DAYS, "total_source_matches": EXPECTED_FIXTURES,
        "r2_files_written": 0, "live_upload": "NOT_RUN",
        "canonical_matches_written": 0, "canonical_results_written": 0,
        "utc_kickoff_verified": 0, "independent_finals_verified": 0,
    }
    return selected, plan


def partitions(rows: list[dict], day: date) -> tuple[list[dict], list[dict]]:
    matches, results, fingerprints = [], [], set()
    if not rows:
        raise ValueError("TR_EMPTY_DAY")
    for r in rows:
        if (r["league_id"] != tr.LEAGUE_ID or r["season"] != tr.SEASON
                or r["source_date"] != day.isoformat()
                or r["source_url"] != tr.SOURCE_URL
                or r["source_snapshot_commit"] != tr.SOURCE_COMMIT
                or r["licence"] != tr.SOURCE_LICENSE
                or r["start_time_utc"] is not None
                or r["utc_kickoff_verified"] or r["final_confirmed"]):
            raise ValueError("TR_SOURCE_PROVENANCE_OR_UTC_INVALID")
        fid = r["source_fingerprint"]
        if len(fid) != 64 or fid in fingerprints:
            raise ValueError("TR_SOURCE_DUPLICATE_FINGERPRINT")
        fingerprints.add(fid)
        common = {
            "source": "openfootball", "source_fingerprint": fid,
            "league_id": tr.LEAGUE_ID, "season": tr.SEASON,
            "source_date": day.isoformat(), "source_time_raw": r["source_time_raw"],
            "start_time_utc": None, "home_team": r["home_team"],
            "away_team": r["away_team"], "source_url": tr.SOURCE_URL,
            "source_snapshot_commit": tr.SOURCE_COMMIT, "licence": tr.SOURCE_LICENSE,
            "final_confirmed": False,
        }
        matches.append({**common, "source_status": r["source_status"], "utc_kickoff_verified": False})
        if r["source_score_ft"] is not None:
            home, away = r["source_score_ft"]
            if any(type(x) is not int or x < 0 for x in (home, away)):
                raise ValueError("TR_SOURCE_SCORE_INVALID")
            results.append({**common, "home_score_reported": home,
                            "away_score_reported": away,
                            "result_status": "SOURCE_FT_SCORE_UNVERIFIED"})
    matches.sort(key=lambda row: row["source_fingerprint"])
    results.sort(key=lambda row: row["source_fingerprint"])
    return matches, results


def upload_batch(selected: list[tuple[date, list[dict]]], *, store) -> dict:
    report = {
        "status": "SOURCE_ARCHIVE_VERIFIED", "league": tr.LEAGUE_ID,
        "season": tr.SEASON, "source_snapshot_commit": tr.SOURCE_COMMIT,
        "r2_files_written": 0, "r2_files_reused": 0,
        "source_rows_archived": 0, "verified_r2_keys": [],
        "sha256_status": "NOT_RUN", "live_upload": "NOT_RUN",
        "canonical_matches_written": 0, "canonical_results_written": 0,
        "utc_kickoff_verified": 0, "independent_finals_verified": 0,
    }
    # Validate all selected partitions before the first remote write.
    partitions_by_day = [(day, partitions(rows, day)) for day, rows in selected]
    for day, (matches, results) in partitions_by_day:
        for dataset, data in (("source_matches", matches), ("source_results", results)):
            if not data:
                continue
            key = f"{dataset}/season={tr.SEASON}/league={tr.LEAGUE_ID}/date={day.isoformat()}.parquet"
            existed = store.head_object(key) is not None
            receipt = archive_partition(
                store, dataset=dataset, season=tr.SEASON, league=tr.LEAGUE_ID,
                day=day, rows=data, retries=2,
            )
            if receipt.key != key or receipt.row_count != len(data):
                raise RuntimeError("TR_SOURCE_ARCHIVE_RECEIPT_MISMATCH")
            report["verified_r2_keys"].append({
                "key": key, "rows": receipt.row_count,
                "bytes": receipt.size, "sha256": receipt.checksum,
            })
            report["r2_files_reused" if existed else "r2_files_written"] += 1
            report["source_rows_archived"] += receipt.row_count
    report["sha256_status"] = "VERIFIED_READBACK"
    report["live_upload"] = "SOURCE_ONLY_VERIFIED"
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-index", type=int, default=0)
    parser.add_argument("--batch-size", type=int, default=7)
    parser.add_argument("--league", default=tr.LEAGUE_ID)
    parser.add_argument("--season", default=tr.SEASON)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--approval", default="")
    args = parser.parse_args(argv)
    if (args.league != tr.LEAGUE_ID or args.season != tr.SEASON
            or args.dry_run == args.live
            or (args.live and args.approval != APPROVAL)):
        print(json.dumps({"status": "BLOCKED", "error_code": "TR_EXPLICIT_SCOPE_MODE_OR_APPROVAL_REQUIRED",
                          "live_upload": "NOT_RUN"}))
        return 2
    try:
        payload = tr.fetch_source(tr.SEASON)
        selected, plan = validate_and_plan(payload, args.start_index, args.batch_size)
        if args.dry_run:
            print(json.dumps(plan, sort_keys=True))
            return 0
        settings = get_settings()
        if settings.r2_configuration_issues:
            print(json.dumps({"status": "BLOCKED", "error_code": "R2_NOT_CONFIGURED",
                              "live_upload": "NOT_RUN"}))
            return 1
        report = upload_batch(selected, store=R2ObjectStore(settings=settings))
        report.update({"start_index": args.start_index, "batch_size": args.batch_size,
                       "selected_days": plan["selected_days"],
                       "matches_found": plan["matches_found"],
                       "source_scores_found": plan["source_scores_found"]})
        print(json.dumps(report, sort_keys=True))
        # PyArrow's native teardown can abort after verified multi-file writes
        # on the hosted runner. All synchronous R2 HEAD/GET checks are complete.
        # Flush the machine-verifiable receipt before exiting; never use this
        # path for partial/failed uploads.
        sys.stdout.flush()
        os._exit(0)
    except Exception as exc:
        print(json.dumps({"status": "BLOCKED_OR_PARTIAL", "error_code": type(exc).__name__,
                          "detail": str(exc)[:180], "live_upload": "NOT_VERIFIED"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
