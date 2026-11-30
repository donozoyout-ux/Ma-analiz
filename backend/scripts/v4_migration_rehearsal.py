"""Run the gated V4 migration and rollback only on disposable PostgreSQL 18."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

from scripts.v4_backup_verify import fingerprint
from scripts.v4_database_preflight import BASE, HEAD, begin_read, catalog, connect, target
from scripts.v4_restore_rehearsal import isolated

BACKEND = Path(__file__).resolve().parents[1]
STEPS = ("0011_prediction_ledger", "0012_prediction_evidence", HEAD)
LEDGER = {"prediction_publications", "prediction_evidence", "prediction_settlements"}


def alembic(dsn, command, revision, *, failure=None):
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("PG")}
    env["DATABASE_URL"] = dsn
    result = subprocess.run([sys.executable, "-m", "alembic", command, revision], cwd=BACKEND,
                            env=env, capture_output=True, timeout=120)
    if (failure is None and result.returncode != 0) or (
            failure is not None and (result.returncode == 0 or failure.encode() not in result.stderr)):
        raise ValueError("UNEXPECTED_MIGRATION_RESULT")


def read_inventory(info):
    with connect(info) as conn:
        begin_read(conn)
        return fingerprint(conn)


def rehearse(dsn):
    info = target(dsn)
    isolated(info, "ledger71")
    before = read_inventory(info)
    if before["alembic"] != [BASE] or LEDGER & before["row_counts"].keys():
        raise ValueError("BASELINE_0010_REQUIRED")
    if min(before["row_counts"].get(table, 0) for table in ("active_matches", "match_results")) < 1:
        raise ValueError("REPRESENTATIVE_BASELINE_REQUIRED")
    for revision in STEPS:
        alembic(dsn, "upgrade", revision)
        if read_inventory(info)["alembic"] != [revision]:
            raise ValueError("MIGRATION_REVISION_MISMATCH")
    migrated = read_inventory(info)
    if not LEDGER <= migrated["row_counts"].keys() or any(
            migrated["row_counts"].get(table) != count for table, count in before["row_counts"].items()):
        raise ValueError("BASELINE_TABLES_CHANGED")
    if any(migrated["critical_records"].get(table) != checksum
           for table, checksum in before["critical_records"].items() if table != "alembic_version"):
        raise ValueError("BASELINE_CRITICAL_RECORDS_CHANGED")
    alembic(dsn, "upgrade", HEAD)
    if read_inventory(info) != migrated:
        raise ValueError("MIGRATION_REPLAY_CHANGED_SCHEMA")
    alembic(dsn, "downgrade", BASE)
    if read_inventory(info) != before:
        raise ValueError("ROLLBACK_CHANGED_BASELINE")
    alembic(dsn, "upgrade", HEAD)
    if read_inventory(info) != migrated:
        raise ValueError("REUPGRADE_CHANGED_SCHEMA")
    return {"status": "V4_MIGRATION_REHEARSAL_PASSED", "scope": "ISOLATED_POSTGRES_18",
            "revisions": [BASE, *STEPS], "baseline_tables_preserved": len(before["row_counts"]),
            "empty_rollback": "PASS", "replay": "PASS"}


def protected_rollback(dsn):
    info = target(dsn)
    isolated(info, "ledger71")
    with connect(info) as conn:
        begin_read(conn)
        if catalog(conn)[2] != [HEAD] or not conn.execute(
            "SELECT EXISTS(SELECT 1 FROM public.prediction_publications WHERE market='V4_BUNDLE')"
        ).fetchone()[0]:
            raise ValueError("POPULATED_LEDGER_REQUIRED")
    before = read_inventory(info)
    alembic(dsn, "downgrade", BASE, failure="V4_LEDGER_NOT_EMPTY")
    if read_inventory(info) != before:
        raise ValueError("REJECTED_ROLLBACK_CHANGED_DATABASE")
    return {"status": "POPULATED_LEDGER_ROLLBACK_BLOCKED", "scope": "ISOLATED_POSTGRES_18"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    flags = parser.add_mutually_exclusive_group()
    flags.add_argument("--execute", action="store_true")
    flags.add_argument("--verify-populated-rollback", action="store_true")
    args = parser.parse_args()
    if not (args.execute or args.verify_populated_rollback):
        print(json.dumps({"status": "V4_MIGRATION_REHEARSAL_BLOCKED", "reason": "EXPLICIT_EXECUTION_REQUIRED"}))
        return 1
    try:
        dsn = os.environ["V4_ISOLATED_MIGRATION_URL"]
        print(json.dumps(protected_rollback(dsn) if args.verify_populated_rollback else rehearse(dsn)))
        return 0
    except Exception:
        print(json.dumps({"status": "V4_MIGRATION_REHEARSAL_BLOCKED", "reason": "ISOLATION_OR_MIGRATION_CHECK_FAILED"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
