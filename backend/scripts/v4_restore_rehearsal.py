"""Authenticate a backup and actually restore to an empty isolated PostgreSQL 18 DB."""
import argparse
import json
import os
from pathlib import Path
import subprocess

from scripts.v4_backup_verify import fingerprint, pg_env, read_backup
from scripts.v4_database_preflight import begin_read, catalog, connect, target

DATABASES = {"ledger71", "ma_v4_restore"}
MARKER = "ma-analiz-v4-disposable"


def isolated(info, database):
    if (info.get("host") != "127.0.0.1" or info.get("port") != "55471"
            or database not in DATABASES or info.get("dbname") != database or info.get("user") != "ledger_test"):
        raise ValueError("ISOLATED_TARGET_REQUIRED")
    with connect(info) as conn:
        begin_read(conn)
        actual, version, replica = conn.execute("""SELECT current_database(),
            current_setting('server_version_num')::int, pg_is_in_recovery()""").fetchone()
        marker = conn.execute("SELECT current_setting('ma_v4.rehearsal',true)").fetchone()[0]
        if (actual, version // 10000, replica, marker) != (database, 18, False, MARKER):
            raise ValueError("ISOLATED_POSTGRES_18_REQUIRED")


def restore(info, directory, key):
    isolated(info, "ma_v4_restore")
    archive, manifest = read_backup(directory, key)
    with connect(info) as conn:
        begin_read(conn)
        user_objects = conn.execute("""SELECT EXISTS(SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg_toast%'
              AND c.relkind IN ('r','p','v','m','f','S'))""").fetchone()[0]
        if user_objects or catalog(conn)[1]:
            raise ValueError("RESTORE_TARGET_NOT_EMPTY")
    result = subprocess.run(["pg_restore", "--dbname=ma_v4_restore", "--no-password", "--exit-on-error",
                             "--single-transaction", "--no-owner", "--no-privileges"],
                            input=archive, env=pg_env(info), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
    if result.returncode:
        raise ValueError("PG_RESTORE_FAILED")
    with connect(info) as conn:
        begin_read(conn)
        actual = fingerprint(conn)
    if actual != manifest["inventory"]:
        mismatches = sorted(key for key in actual if actual[key] != manifest["inventory"].get(key))
        raise ValueError("RESTORED_SCHEMA_OR_DATA_MISMATCH:" + ",".join(mismatches))
    return {"status": "BACKUP_RESTORE_VERIFIED", "scope": manifest["scope"], "alembic": actual["alembic"],
            "tables": len(actual["row_counts"]), "foreign_keys": actual["foreign_keys"], "row_counts": actual["row_counts"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path)
    parser.add_argument("--key-file", required=True, type=Path)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    try:
        if not args.execute:
            raise ValueError("EXPLICIT_EXECUTION_REQUIRED")
        info = target(os.environ["V4_ISOLATED_RESTORE_URL"])
        if args.key_file.stat().st_size != 32:
            raise ValueError("INVALID_KEY_FILE")
        print(json.dumps(restore(info, args.directory, args.key_file.read_bytes())))
        return 0
    except Exception:
        print(json.dumps({"status": "BACKUP_RESTORE_BLOCKED", "reason": "ISOLATION_BACKUP_OR_RESTORE_CHECK_FAILED"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
