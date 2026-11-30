"""Read-only V4 target verification. Reports intentionally contain no DSN."""
import argparse
import json
import os
import re

import psycopg
from psycopg.conninfo import conninfo_to_dict

SERVICE_ID = "srv-dbu6sc0jo6nc738c8dqg"
BASE = "0010_active_statistics"
HEAD = "0013_prediction_bundle"
TABLES = frozenset("active_matches active_odds active_statistics alembic_version archive_jobs bookmakers coupon_items coupons daily_metrics historical_ingest_days job_runs lessons match_analyses match_results notification_deliveries predictions system_settings users".split())
CRITICAL = ("active_matches", "match_results", "match_analyses", "predictions", "alembic_version")


def target(dsn):
    return conninfo_to_dict(dsn.replace("postgresql+psycopg://", "postgresql://", 1))


def connect(info):
    # Explicit values only. Never allow libpq service files or startup overrides here.
    allowed = {"host", "port", "dbname", "user", "password", "sslmode", "sslrootcert"}
    if set(info) - allowed or not {"host", "dbname", "user"} <= info.keys():
        raise ValueError("UNSUPPORTED_CONNECTION_OPTIONS")
    if any(os.getenv(key) for key in ("PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE")):
        raise ValueError("UNSUPPORTED_LIBPQ_ENVIRONMENT")
    return psycopg.connect(**{"port": "5432", **info}, connect_timeout=5, options="-c statement_timeout=30000 -c timezone=UTC")


def catalog(conn):
    identity = conn.execute("SELECT current_database(), current_setting('server_version_num')::int, pg_is_in_recovery()").fetchone()
    tables = sorted(row[0] for row in conn.execute("SELECT tablename FROM pg_catalog.pg_tables WHERE schemaname='public'"))
    revision = [row[0] for row in conn.execute("SELECT version_num FROM public.alembic_version ORDER BY 1")] if "alembic_version" in tables else []
    return identity, tables, revision


def identity_status(info, observed, *, resource_id, expected_database, service_id):
    if service_id != SERVICE_ID or not re.fullmatch(r"dpg-[a-z0-9]+-a", resource_id or "") or not expected_database:
        return "DATABASE_IDENTITY_UNVERIFIED"
    host = info.get("host", "")
    # Render internal resource name, never a prefix match or an external pooler alias.
    if (host != resource_id or info.get("port", "5432") != "5432"
            or info.get("dbname") != expected_database or observed != expected_database):
        return "DATABASE_IDENTITY_MISMATCH"
    return "DATABASE_IDENTITY_VERIFIED"


def inspect(conn, info, resource_id, expected_database, service_id):
    (database, version, replica), tables, revisions = catalog(conn)
    return {"status": identity_status(info, database, resource_id=resource_id, expected_database=expected_database,
                                      service_id=service_id), "resource_id": resource_id,
            "postgres_major": version // 10000, "replica": replica, "alembic": [r for r in revisions if r in {BASE, HEAD}],
            "public_tables": len(tables), "expected_tables": TABLES <= set(tables),
            "ledger_roles": conn.execute("SELECT count(*) FROM pg_roles WHERE rolname IN ('ma_ledger_reader','ma_ledger_writer','ma_ledger_verifier','ma_ledger_result_verifier')").fetchone()[0]}


def begin_read(conn):
    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resource-id", required=True)
    parser.add_argument("--expected-database", required=True)
    args = parser.parse_args()
    report = {"status": "DATABASE_IDENTITY_UNVERIFIED"}
    try:
        info = target(os.environ["DATABASE_URL"])
        preliminary = identity_status(info, info.get("dbname"), resource_id=args.resource_id,
                                      expected_database=args.expected_database, service_id=os.getenv("RENDER_SERVICE_ID"))
        report["status"] = preliminary
        if preliminary == "DATABASE_IDENTITY_VERIFIED":
            report["status"] = "DATABASE_IDENTITY_UNVERIFIED"
            with connect(info) as conn:
                begin_read(conn)
                report = inspect(conn, info, args.resource_id, args.expected_database, os.getenv("RENDER_SERVICE_ID"))
    except (KeyError, ValueError, psycopg.Error):
        report = {"status": "DATABASE_IDENTITY_UNVERIFIED"}
    print(json.dumps(report))
    return 0 if report["status"] == "DATABASE_IDENTITY_VERIFIED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
