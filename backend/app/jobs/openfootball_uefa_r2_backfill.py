"""One-day source-only UCL R2 archive; never claim a verified sporting final.

Source data has bare HH:MM without guaranteed UTC offset, so write to
source_matches/ and source_results/, NOT canonical matches/ or results/.
A VERIFIED R2 receipt certifies bytes/checksum/row count, not score finality.
"""
from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timezone

from app.core.config import get_settings
from app.providers.openfootball_uefa import (
    LEAGUE_ID, SOURCE_LICENSE, SOURCE_URL, fetch_uefa_cl_data, parse_uefa_cl,
)
from app.storage.archive import archive_partition
from app.storage.r2 import R2ObjectStore

DAY = date(2024, 9, 17)
SEASON = "2024-2025"
APPROVAL = "ARCHIVE_ONE_DAY_UCL_SOURCE_EVIDENCE_ONLY"
DATASETS = ("source_matches", "source_results")


class SourceArchiveBlocked(ValueError):
    pass


def source_partitions(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """Flatten source records to deterministic, unverified source observations."""
    if len(rows) != 6:
        raise SourceArchiveBlocked("FIRST_DAY_EXPECTS_SIX_MATCHES")
    matches, results, seen = [], [], set()
    for row in rows:
        if row.get("league_id") != LEAGUE_ID or row.get("season") != SEASON:
            raise SourceArchiveBlocked("WRONG_LEAGUE_OR_SEASON")
        if row.get("source_date") != DAY.isoformat():
            raise SourceArchiveBlocked("WRONG_DAY")
        if row.get("source_url") != SOURCE_URL or row.get("licence") != SOURCE_LICENSE:
            raise SourceArchiveBlocked("INVALID_PROVENANCE")
        if row.get("start_time") is not None or row.get("final_confirmed"):
            raise SourceArchiveBlocked("UNVERIFIED_UTC_OR_FINAL_CLAIM")
        if "KICKOFF_TIMEZONE_NOT_DECLARED" not in row.get("issues", []):
            raise SourceArchiveBlocked("MISSING_TIMEZONE_WARNING")
        fingerprint = row.get("record_fingerprint")
        if not isinstance(fingerprint, str) or len(fingerprint) != 64 or fingerprint in seen:
            raise SourceArchiveBlocked("INVALID_OR_DUPLICATE_FINGERPRINT")
        seen.add(fingerprint)
        score = row.get("reported_score")
        if not isinstance(score, list) or len(score) != 2 or any(
            not isinstance(v, int) or isinstance(v, bool) or v < 0 for v in score
        ):
            raise SourceArchiveBlocked("SOURCE_FULL_TIME_SCORE_REQUIRED")
        common = {
            "source": "openfootball",
            "source_fingerprint": fingerprint,
            "league_id": LEAGUE_ID,
            "season": SEASON,
            "source_date": row["source_date"],
            "source_time_raw": row.get("source_time_raw"),
            "start_time_utc": None,
            "home_team": row["home_team"],
            "away_team": row["away_team"],
            "source_url": SOURCE_URL,
            "licence": SOURCE_LICENSE,
        }
        matches.append({
            **common, "source_status": "FT_SCORE_REPORTED",
            "utc_kickoff_verified": False, "final_confirmed": False,
        })
        results.append({
            **common, "home_score_reported": score[0],
            "away_score_reported": score[1],
            "result_status": "SOURCE_FT_SCORE_UNVERIFIED",
            "final_confirmed": False,
        })
    matches.sort(key=lambda r: r["source_fingerprint"])
    results.sort(key=lambda r: r["source_fingerprint"])
    return matches, results


def target_key(dataset: str) -> str:
    if dataset not in DATASETS:
        raise SourceArchiveBlocked("UNREVIEWED_DATASET")
    return f"{dataset}/season={SEASON}/league={LEAGUE_ID}/date={DAY.isoformat()}.parquet"


def dry_run(rows: list[dict]) -> dict:
    matches, scores = source_partitions(rows)
    return {
        "status": "DRY_RUN", "league": LEAGUE_ID,
        "season": SEASON, "day": DAY.isoformat(),
        "matches_found": len(matches), "source_full_time_scores": len(scores),
        "utc_kickoff_verified": 0, "independent_finals_verified": 0,
        "r2_files_written": 0, "live_upload": "NOT_RUN",
        "target_keys": [target_key(d) for d in DATASETS],
    }


def archive_one_day(rows: list[dict], *, store, tracker=None) -> dict:
    matches, scores = source_partitions(rows)
    report = {
        "status": "LIVE_SOURCE_ARCHIVE_VERIFIED", "league": LEAGUE_ID,
        "season": SEASON, "day": DAY.isoformat(),
        "matches_found": len(matches), "source_scores_found": len(scores),
        "canonical_matches_written": 0, "canonical_results_written": 0,
        "source_rows_archived": 0, "r2_files_written": 0,
        "r2_files_reused": 0, "sha256_status": "NOT_RUN",
        "verified_r2_keys": [], "independent_finals_verified": 0,
        "utc_kickoff_verified": 0, "source_only": True,
        "live_upload": "NOT_RUN",
    }
    for dataset, records in zip(DATASETS, (matches, scores)):
        key = target_key(dataset)
        existed = store.head_object(key) is not None
        receipt = archive_partition(
            store, dataset=dataset, season=SEASON, league=LEAGUE_ID,
            day=DAY, rows=records, tracker=tracker, retries=2,
        )
        if receipt.key != key or receipt.row_count != len(records):
            raise RuntimeError("ARCHIVE_RECEIPT_MISMATCH")
        report["verified_r2_keys"].append({
            "key": key, "rows": receipt.row_count,
            "bytes": receipt.size, "sha256": receipt.checksum,
        })
        report["r2_files_reused" if existed else "r2_files_written"] += 1
        report["source_rows_archived"] += receipt.row_count
    report["sha256_status"] = "VERIFIED_READBACK"
    report["live_upload"] = "SOURCE_ONLY_VERIFIED"
    return report


def sql_tracker_for_production():
    """Optional ledger, validated by DB identity. Never delete SQL rows."""
    from app.db.session import SessionLocal
    from app.storage.archive import SQLArchiveTracker
    from sqlalchemy import text
    session = SessionLocal()
    try:
        db = session.execute(text("SELECT current_database()")).scalar_one()
        migration = session.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        if db != "cbcxbcxbcv" or migration not in {"0010_active_statistics", "0011_daily_result_evidence"}:
            raise SourceArchiveBlocked("PRODUCTION_DATABASE_IDENTITY_OR_SCHEMA_MISMATCH")
    except Exception:
        session.close()
        raise
    return session, SQLArchiveTracker(session)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat, default=DAY)
    parser.add_argument("--league", default=LEAGUE_ID)
    parser.add_argument("--season", default=SEASON)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--approval", default="")
    parser.add_argument("--with-sql-ledger", action="store_true")
    args = parser.parse_args(argv)

    if args.date != DAY or args.league != LEAGUE_ID or args.season != SEASON:
        print(json.dumps({"status": "BLOCKED", "error_code": "UNREVIEWED_SCOPE"}))
        return 2
    if args.live == args.dry_run or (args.live and args.approval != APPROVAL):
        print(json.dumps({"status": "BLOCKED", "error_code": "EXPLICIT_ONE_DAY_MODE_AND_APPROVAL_REQUIRED"}))
        return 2

    try:
        payload = fetch_uefa_cl_data("2024-25")
        source_rows = parse_uefa_cl(
            payload, args.date, observed_at=datetime.now(timezone.utc),
            source_url=SOURCE_URL,
        )
        plan = dry_run(source_rows)
    except Exception as exc:
        print(json.dumps({
            "status": "SOURCE_BLOCKED", "error_code": type(exc).__name__,
            "r2_files_written": 0, "live_upload": "NOT_RUN",
        }))
        return 1
    if args.dry_run:
        print(json.dumps(plan, sort_keys=True))
        return 0

    settings = get_settings()
    if settings.r2_configuration_issues:
        print(json.dumps({
            "status": "BLOCKED", "error_code": "R2_NOT_CONFIGURED",
            "missing_or_invalid": list(settings.r2_configuration_issues),
            "r2_files_written": 0, "live_upload": "NOT_RUN",
        }))
        return 1

    session = None
    try:
        store = R2ObjectStore(settings=settings)
        tracker = None
        if args.with_sql_ledger:
            session, tracker = sql_tracker_for_production()
        result = archive_one_day(source_rows, store=store, tracker=tracker)
        result["sql_ledger"] = "OBJECT_VERIFIED_RECEIPTS" if tracker else "NOT_RUN_SOURCE_ONLY_R2"
        print(json.dumps(result, sort_keys=True))
        return 0
    except Exception as exc:
        print(json.dumps({
            "status": "BLOCKED_OR_PARTIAL", "error_code": type(exc).__name__,
            "r2_files_written": "CHECK_TARGET_KEYS",
            "live_upload": "NOT_VERIFIED",
            "target_keys": plan["target_keys"],
        }))
        return 1
    finally:
        if session is not None:
            session.close()


if __name__ == "__main__":
    raise SystemExit(main())
