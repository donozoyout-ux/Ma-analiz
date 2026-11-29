"""Build an immutable, read-only R2 UI index from verified Turkish source partitions.

An index never confirms sporting FINAL, never writes SQL or deletes records.
All underlying R2 source_matches/source_results are independently HEAD/GET
verified (SHA256, row count, source fingerprint) before publishing the index.
"""
from __future__ import annotations

import argparse
from datetime import date
import hashlib
import json
import sys
import os

from app.providers import openfootball_tr as tr24
from app.providers import openfootball_tr_2025 as tr25
from app.core.config import get_settings
from app.storage.r2 import R2ObjectStore, parquet_rows
from app.storage.archive import archive_partition

SOURCES = {
    "2024-2025": (tr24, 342, 338, 139, date(2024, 8, 9)),
    "2025-2026": (tr25, 306, 90, 78, date(2025, 8, 8)),
}
APPROVAL = "TR1_SOURCE_SEASON_INDEX_ONLY_V1"


def key_for(season: str) -> str:
    if season not in SOURCES:
        raise ValueError("TR_INDEX_UNREVIEWED_SEASON")
    return f"source_season_index/season={season}/league=tr.1/date={SOURCES[season][4].isoformat()}.parquet"


def _verified_rows(store, key: str, expected: int) -> list[dict]:
    info = store.head_object(key)
    if not info or not info.metadata:
        raise ValueError("TR_SOURCE_ARCHIVE_NOT_FOUND")
    data = store.get_object(key)
    digest = hashlib.sha256(data).hexdigest()
    if (info.size != len(data) or info.metadata.get("sha256") != digest
            or info.metadata.get("archive-key") != key
            or info.metadata.get("row-count") != str(expected)):
        raise ValueError("TR_SOURCE_ARCHIVE_CHECKSUM_OR_METADATA_INVALID")
    rows = parquet_rows(data)
    if len(rows) != expected:
        raise ValueError("TR_SOURCE_ARCHIVE_ROW_COUNT_INVALID")
    return rows


def collect_index(store, season: str) -> list[dict]:
    tr, expected_matches, expected_scores, expected_days, _ = SOURCES[season]
    payload = tr.fetch_source(season)
    summary = tr.source_summary(payload)
    if (summary["fixtures"], summary["source_ft_score_rows"], summary["source_days"]) != (
        expected_matches, expected_scores, expected_days
    ):
        raise ValueError("TR_INDEX_PINNED_SOURCE_CHANGED")
    dates = sorted({date.fromisoformat(r["date"]) for r in payload["matches"]})
    output = []
    fingerprints = set()
    scored = 0
    for day in dates:
        expected = tr.parse_day(payload, day)
        by_fingerprint = {r["source_fingerprint"]: r for r in expected}
        if len(by_fingerprint) != len(expected):
            raise ValueError("TR_INDEX_DUPLICATE_SOURCE_FINGERPRINT")
        prefix = f"season={season}/league=tr.1/date={day.isoformat()}.parquet"
        matches = _verified_rows(store, "source_matches/" + prefix, len(expected))
        expected_results = {r["source_fingerprint"]: r["source_score_ft"] for r in expected
                            if r["source_score_ft"] is not None}
        results = (_verified_rows(store, "source_results/" + prefix, len(expected_results))
                   if expected_results else [])
        if len(matches) != len(expected) or {m["source_fingerprint"] for m in matches} != set(by_fingerprint):
            raise ValueError("TR_INDEX_MATCH_IDENTITY_MISMATCH")
        reported = {r["source_fingerprint"]: r for r in results}
        if len(reported) != len(results) or set(reported) != set(expected_results):
            raise ValueError("TR_INDEX_RESULT_IDENTITY_MISMATCH")
        for fid, original in by_fingerprint.items():
            if fid in fingerprints:
                raise ValueError("TR_INDEX_DUPLICATE_SEASON_FINGERPRINT")
            fingerprints.add(fid)
            match = next(m for m in matches if m["source_fingerprint"] == fid)
            if (match["league_id"] != "tr.1" or match["season"] != season
                    or match["source_date"] != day.isoformat()
                    or match["source_snapshot_commit"] != tr.SOURCE_COMMIT
                    or match["source_url"] != tr.SOURCE_URL
                    or match["final_confirmed"] or match["start_time_utc"] is not None
                    or match["home_team"] != original["home_team"]
                    or match["away_team"] != original["away_team"]):
                raise ValueError("TR_INDEX_MATCH_SOURCE_MISMATCH")
            ft = expected_results.get(fid)
            if ft is not None:
                result = reported[fid]
                if (result["home_score_reported"] != ft[0]
                        or result["away_score_reported"] != ft[1]
                        or result["result_status"] != "SOURCE_FT_SCORE_UNVERIFIED"
                        or result["final_confirmed"]):
                    raise ValueError("TR_INDEX_RESULT_SOURCE_MISMATCH")
                scored += 1
            output.append({
                "id": fid, "date": day.isoformat(), "home_team": match["home_team"],
                "away_team": match["away_team"], "round": "—",
                "status": "SOURCE_REPORTED" if ft is not None else "FIXTURE_ONLY",
                "regulation": ft, "verification": "SOURCE_REPORTED_NOT_INDEPENDENTLY_VERIFIED",
                "league": "tr.1", "season": season, "source": "OpenFootball",
            })
    if len(output) != expected_matches or scored != expected_scores or len(dates) != expected_days:
        raise ValueError("TR_INDEX_SEASON_TOTALS_INVALID")
    output.sort(key=lambda r: (r["date"], r["id"]))
    return output


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--season", choices=tuple(SOURCES), required=True)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--approval", default="")
    args = parser.parse_args(argv)
    if (args.live == args.dry_run or (args.live and args.approval != APPROVAL)):
        print(json.dumps({"status": "BLOCKED", "error_code": "TR_INDEX_EXPLICIT_MODE_OR_APPROVAL_REQUIRED"}))
        return 2
    try:
        settings = get_settings()
        if settings.r2_configuration_issues:
            raise ValueError("TR_INDEX_R2_NOT_CONFIGURED")
        store = R2ObjectStore(settings=settings)
        rows = collect_index(store, args.season)
        if args.dry_run:
            print(json.dumps({"status": "DRY_RUN", "season": args.season, "rows": len(rows)}))
            return 0
        receipt = archive_partition(
            store, dataset="source_season_index", season=args.season, league="tr.1",
            day=SOURCES[args.season][4], rows=rows, retries=2,
        )
        if receipt.key != key_for(args.season) or receipt.row_count != len(rows):
            raise ValueError("TR_INDEX_RECEIPT_INVALID")
        print(json.dumps({
            "status": "SOURCE_SEASON_INDEX_VERIFIED", "season": args.season,
            "matches": len(rows), "source_scores": sum(r["regulation"] is not None for r in rows),
            "r2_key": receipt.key, "sha256": receipt.checksum, "rows": receipt.row_count,
            "canonical_final_claims": 0, "sql_writes": 0,
        }, sort_keys=True))
        sys.stdout.flush()
        os._exit(0)
    except Exception as exc:
        print(json.dumps({"status": "BLOCKED_OR_PARTIAL", "error_code": type(exc).__name__,
                          "detail": str(exc)[:120]}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
