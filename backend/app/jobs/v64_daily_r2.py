"""V6.4 SQL-free daily collection rehearsal.

No production write or scheduler activation: the only persisted output is
an optional, exclusive local JSON review file. R2 access uses dedicated
read-only credentials and the already approved source collectors.
"""
from argparse import ArgumentParser
from datetime import date, datetime, timedelta
from pathlib import Path
from os import getenv
import json

from botocore.config import Config

from app.api.daily_fixtures import ISTANBUL, collect_fixtures
from app.core.config import Settings
from app.jobs.daily_analysis_worker import ArchiveReads
from app.jobs.european_league_r2 import BUCKET, LEAGUES, source_block
from app.storage.r2 import InMemoryObjectStore, R2ObjectStore
from app.storage.r2_daily import canonical, latest_snapshot, rehearse_snapshot

MAX_READS = 180


def clock():
    return datetime.now(ISTANBUL)


def review(day, source, *, collector=collect_fixtures, now=clock):
    """Collect a source report, then exercise immutable write/readback in memory."""
    started = now()
    if started.utcoffset() is None or not -1 <= (day - started.astimezone(ISTANBUL).date()).days <= 1:
        raise ValueError("DAILY_COLLECTION_DAY_OUTSIDE_WINDOW")
    reads = ArchiveReads(source, limit=MAX_READS)
    report = collector(reads, day, started)
    observed = now()
    if observed.utcoffset() is None or observed < started:
        raise ValueError("DAILY_COLLECTION_CLOCK_INVALID")
    season = f"{day.year - (day.month < 7)}-{day.year + (day.month >= 7)}"
    failures = report["failures"]
    blocked = report["blocked_leagues"]
    expected_blocked = {league for league in LEAGUES if source_block(league, season)}
    if (expected_blocked - {item["league_id"] for item in blocked}
            or any(row["season"] != season or row["league_id"] not in LEAGUES
                   or source_block(row["league_id"], season) for row in report["matches"])):
        raise ValueError("DAILY_COLLECTION_SOURCE_SCOPE")
    outcome = {"mode": "DRY_RUN", "day": day.isoformat(), "matches": len(report["matches"]),
               "failed_sources": len(failures), "blocked_leagues": blocked,
               "production_sql_write": 0, "production_r2_write": 0,
               "source_calls": dict(reads.calls)}
    # A partially observed bulletin must not replace a complete daily snapshot.
    if failures:
        return {**outcome, "status": "PARTIAL", "publication": "NO_GO"}, None
    memory = InMemoryObjectStore()
    receipt = rehearse_snapshot(memory, day, report, observed)
    repeat = rehearse_snapshot(memory, day, report, observed)
    snapshot = latest_snapshot(memory, day, now=observed)
    if repeat["status"] != "UNCHANGED" or repeat["sha256"] != receipt["sha256"] or snapshot is None:
        raise RuntimeError("DAILY_COLLECTION_READBACK_FAILED")
    return {**outcome, "status": "REVIEW_READY", "publication": "NO_GO",
            "snapshot_sha256": receipt["sha256"], "snapshot_key": receipt["key"],
            "isolated_objects": len(memory.list_objects()), "idempotent": True}, snapshot


def readonly_store():
    # Explicit values prevent silently falling back to regular R2 credentials.
    cfg = Settings(_env_file=None, **{
        name: getenv("V64_READ_" + name.upper()) or None
        for name in ("r2_endpoint", "r2_bucket", "r2_access_key_id", "r2_secret_access_key")
    })
    if not cfg.r2_configured or cfg.r2_bucket != BUCKET:
        raise PermissionError("V64_DEDICATED_READ_ONLY_R2_REQUIRED")
    return R2ObjectStore(settings=cfg, client_config=Config(
        connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 1}
    ))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--day", type=date.fromisoformat)
    parser.add_argument("--dry-run", action="store_true", required=True)
    parser.add_argument("--read-r2", action="store_true",
                        help="Use dedicated read-only R2 credentials and approved fixture sources")
    parser.add_argument("--output", type=Path, help="New local review file; never overwrite")
    args = parser.parse_args()
    day = args.day or clock().date()
    if not args.read_r2:
        print(json.dumps({"status": "NOT_RUN", "reason": "READ_ONLY_ACCESS_NOT_REQUESTED",
                          "publication": "NO_GO", "production_r2_write": 0}))
        return 0
    try:
        store = readonly_store()
        try:
            report, snapshot = review(day, store)
        finally:
            store.client.close()
        if args.output is not None and snapshot is not None:
            with args.output.open("xb") as handle:
                handle.write(canonical(snapshot))
        print(json.dumps(report, ensure_ascii=True))
        return int(report["status"] != "REVIEW_READY")
    except Exception as exc:
        # Never print raw exceptions or credentials.
        print(json.dumps({"status": "BLOCKED", "error_type": type(exc).__name__,
                          "publication": "NO_GO", "production_sql_write": 0,
                          "production_r2_write": 0}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
