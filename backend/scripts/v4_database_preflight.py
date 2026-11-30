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
    # The existing production readiness gate rejects legacy named databases.
    # Never allow this V4 tool to attest or export a target that gate rejects.
    from app.jobs.production_readiness import LEGACY_DATABASE_NAMES
    normalized = expected_database.casefold()
    if normalized in LEGACY_DATABASE_NAMES or normalized.startswith("cb"):
        return "LEGACY_DATABASE_REJECTED"
    host = info.get("host", "")
    # Render internal resource name, never a prefix match or an external pooler alias.
    if (host != resource_id or info.get("port", "5432") != "5432"
            or info.get("dbname") != expected_database or observed != expected_database):
        return "DATABASE_IDENTITY_MISMATCH"
    return "DATABASE_IDENTITY_VERIFIED"


def inputs(resource_id, expected_database, external_host=None):
    if external_host is None:
        info = target(os.environ["DATABASE_URL"])
        service = os.getenv("RENDER_SERVICE_ID")
        return info, identity_status(info, info.get("dbname"), resource_id=resource_id,
                                     expected_database=expected_database, service_id=service)
    # Authorized operators can compare values read from the two Render Dashboard
    # resources without placing either connection URL in argv or reports.
    service = os.getenv("V4_ATTESTED_RENDER_SERVICE_ID")
    app = target(os.environ["V4_RENDER_SERVICE_DATABASE_URL"])
    status = identity_status(app, app.get("dbname"), resource_id=resource_id,
                             expected_database=expected_database, service_id=service)
    if status != "DATABASE_IDENTITY_VERIFIED":
        return {}, status
    direct = target(os.environ["V4_BACKUP_DATABASE_URL"])
    if (not re.fullmatch(re.escape(resource_id) + r"\.[a-z0-9-]*postgres\.render\.com", external_host)
            or direct.get("host") != external_host or direct.get("port", "5432") != "5432"
            or direct.get("dbname") != expected_database or direct.get("sslmode") != "verify-full"):
        return {}, "DATABASE_IDENTITY_MISMATCH"
    return direct, status


def inspect(conn, resource_id, expected_database):
    (database, version, replica), tables, revisions = catalog(conn)
    status = "DATABASE_IDENTITY_VERIFIED" if database == expected_database else "DATABASE_IDENTITY_MISMATCH"
    return {"status": status, "resource_id": resource_id,
            "postgres_major": version // 10000, "replica": replica, "alembic": [r for r in revisions if r in {BASE, HEAD}],
            "public_tables": len(tables), "expected_tables": TABLES <= set(tables),
            "ledger_roles": conn.execute("SELECT count(*) FROM pg_roles WHERE rolname IN ('ma_ledger_reader','ma_ledger_writer','ma_ledger_verifier','ma_ledger_result_verifier')").fetchone()[0]}


def begin_read(conn):
    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resource-id", required=True)
    parser.add_argument("--expected-database", required=True)
    parser.add_argument("--external-host", help="Direct external hostname verified in the Render Dashboard")
    args = parser.parse_args()
    report = {"status": "DATABASE_IDENTITY_UNVERIFIED"}
    try:
        info, preliminary = inputs(args.resource_id, args.expected_database, args.external_host)
        report["status"] = preliminary
        if preliminary == "DATABASE_IDENTITY_VERIFIED":
            report["status"] = "DATABASE_IDENTITY_UNVERIFIED"
            with connect(info) as conn:
                begin_read(conn)
                report = inspect(conn, args.resource_id, args.expected_database)
    except (KeyError, ValueError, psycopg.Error):
        report = {"status": "DATABASE_IDENTITY_UNVERIFIED"}
    print(json.dumps(report))
    return 0 if report["status"] == "DATABASE_IDENTITY_VERIFIED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
