"""Explicit pg_dump backup with authenticated encryption and a consistent manifest."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
from threading import Timer

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from psycopg import sql

from scripts.v4_database_preflight import BASE, CRITICAL, begin_read, catalog, connect, inputs, inspect

MAX_DUMP = 256 * 1024 * 1024


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def normalize_constraint(definition):
    # PostgreSQL dump/restore can deparse the same varchar-array cast as
    # individual text casts. Keep every literal and all other SQL intact.
    literal = r"'(?:[^']|'')*'"
    old = rf"\(ARRAY\[((?:{literal}::character varying(?:, )?)+)\]\)::text\[\]"
    new = rf"ARRAY\[((?:\({literal}::character varying\)::text(?:, )?)+)\]"
    for pattern in (old, new):
        definition = re.sub(pattern, lambda match: "TEXT_ARRAY[" + ",".join(re.findall(literal, match[1])) + "]", definition)
    return definition


def fingerprint(conn):
    _, tables, revisions = catalog(conn)
    counts = {}
    for table in tables:
        query = sql.SQL("SELECT count(*) FROM public.{}").format(sql.Identifier(table))
        counts[table] = conn.execute(query).fetchone()[0]
    columns = conn.execute("""SELECT table_name, column_name, data_type, is_nullable, udt_name, column_default
        FROM information_schema.columns WHERE table_schema='public' ORDER BY table_name, ordinal_position""").fetchall()
    constraints = conn.execute("""SELECT cl.relname, c.conname, pg_get_constraintdef(c.oid)
        FROM pg_constraint c JOIN pg_class cl ON cl.oid=c.conrelid JOIN pg_namespace n ON n.oid=cl.relnamespace
        WHERE n.nspname='public' ORDER BY 1,2""").fetchall()
    indexes = conn.execute("""SELECT tablename,indexname,indexdef FROM pg_indexes
        WHERE schemaname='public' ORDER BY 1,2""").fetchall()
    records = {}
    for table in CRITICAL:
        if table in counts:
            query = sql.SQL("""SELECT md5(COALESCE(string_agg(h, '' ORDER BY h),'')) FROM
                (SELECT md5(row_to_json(t)::text) h FROM public.{} t) rows""").format(sql.Identifier(table))
            records[table] = conn.execute(query).fetchone()[0]
    canonical_constraints = [(table, name, normalize_constraint(definition)) for table, name, definition in constraints]
    return {"alembic": revisions, "row_counts": counts, "schema_sha256": sha256(encode([columns, canonical_constraints, indexes])).hexdigest(),
            "foreign_keys": sum("FOREIGN KEY" in row[2] for row in constraints), "critical_records": records}


def pg_env(info):
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("PG")}
    names = {"host":"HOST", "port":"PORT", "user":"USER", "dbname":"DATABASE", "password":"PASSWORD",
             "sslmode":"SSLMODE", "sslrootcert":"SSLROOTCERT"}
    env.update({"PG" + names[key]: value for key, value in info.items()})
    env["PGCONNECT_TIMEOUT"] = "5"
    env["PGPORT"] = info.get("port", "5432")
    env["PGTZ"] = "UTC"
    return env


def capture_dump(info, snapshot):
    with subprocess.Popen(["pg_dump", "-Fc", "--no-password", "--no-owner", "--no-privileges", "--snapshot=" + snapshot],
                          env=pg_env(info), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        timer = Timer(300, process.kill)
        timer.start()
        try:
            data = process.stdout.read(MAX_DUMP + 1)
            if len(data) > MAX_DUMP:
                process.kill()
                raise ValueError("BACKUP_SIZE_LIMIT")
            if process.wait() or not data.startswith(b"PGDMP"):
                raise ValueError("PG_DUMP_FAILED")
            return data
        finally:
            timer.cancel()


def create_backup(conn, info, directory, key, *, resource_id, scope):
    if scope not in {"ISOLATED", "PRODUCTION"}:
        raise ValueError("UNKNOWN_BACKUP_SCOPE")
    snapshot = conn.execute("SELECT pg_export_snapshot()").fetchone()[0]
    contents = fingerprint(conn)
    plaintext = capture_dump(info, snapshot)
    summary = {"format": "PGDMP_AES256_GCM_V1", "utc": datetime.now(timezone.utc).isoformat(),
               "resource_id": resource_id, "scope": scope, "pg_dump_exit_code": 0,
               "dump_sha256": sha256(plaintext).hexdigest(), "dump_bytes": len(plaintext), "inventory": contents}
    nonce = os.urandom(12)
    blob = nonce + AESGCM(key).encrypt(nonce, plaintext, encode(summary))
    manifest = {**summary, "encrypted_sha256": sha256(blob).hexdigest(), "encrypted_bytes": len(blob)}
    write_new(directory / "backup.dump.enc", blob)
    write_new(directory / "backup.manifest.json", encode(manifest))
    return manifest


def write_new(file, data):
    with os.fdopen(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600), "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def read_backup(directory, key):
    manifest_file = directory / "backup.manifest.json"
    blob_file = directory / "backup.dump.enc"
    if manifest_file.stat().st_size > 1024 * 1024 or blob_file.stat().st_size > MAX_DUMP + 28:
        raise ValueError("BACKUP_SIZE_LIMIT")
    manifest = json.loads(manifest_file.read_bytes())
    blob = blob_file.read_bytes()
    checksum, size = manifest.pop("encrypted_sha256"), manifest.pop("encrypted_bytes")
    if len(blob) != size or sha256(blob).hexdigest() != checksum:
        raise ValueError("ENCRYPTED_BACKUP_CHECKSUM_MISMATCH")
    data = AESGCM(key).decrypt(blob[:12], blob[12:], encode(manifest))
    if not data.startswith(b"PGDMP") or len(data) != manifest["dump_bytes"] or sha256(data).hexdigest() != manifest["dump_sha256"]:
        raise ValueError("BACKUP_CHECKSUM_MISMATCH")
    return data, manifest


def restricted(path, mode_mask):
    if os.name != "posix" or path.is_symlink() or path.stat().st_uid != os.getuid() or path.stat().st_mode & mode_mask:
        raise ValueError("RESTRICTED_POSIX_STORAGE_REQUIRED")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resource-id", required=True)
    parser.add_argument("--expected-database", required=True)
    parser.add_argument("--external-host", help="Direct external hostname verified in the Render Dashboard")
    parser.add_argument("--directory", required=True, type=Path)
    parser.add_argument("--key-file", required=True, type=Path)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    status = "BACKUP_BLOCKED"
    reason = "EXPLICIT_EXECUTION_REQUIRED"
    if args.execute:
        try:
            reason = "APPROVED_ENCRYPTED_STORAGE_REQUIRED"
            if os.getenv("V4_APPROVED_BACKUP_RESOURCE_ID") != args.resource_id:
                raise ValueError(reason)
            restricted(args.directory, 0o077)
            restricted(args.key_file, 0o077)
            root = Path(__file__).resolve().parents[2]
            if (not args.directory.is_dir() or any(args.directory.iterdir()) or
                    args.directory.resolve().is_relative_to(root) or args.key_file.resolve().is_relative_to(root)
                    or args.key_file.stat().st_size != 32):
                raise ValueError(reason)
            info, reason = inputs(args.resource_id, args.expected_database, args.external_host)
            if reason != "DATABASE_IDENTITY_VERIFIED":
                raise ValueError(reason)
            with connect(info) as conn:
                begin_read(conn)
                report = inspect(conn, args.resource_id, args.expected_database)
                reason = "LIVE_IDENTITY_OR_SCHEMA_UNVERIFIED"
                if (report["status"] != "DATABASE_IDENTITY_VERIFIED" or not report["expected_tables"]
                        or report["alembic"] != [BASE] or report["replica"]):
                    raise ValueError(reason)
                reason = "BACKUP_EXECUTION_FAILED"
                manifest = create_backup(conn, info, args.directory, args.key_file.read_bytes(),
                                         resource_id=args.resource_id, scope="PRODUCTION")
            print(json.dumps({"status": "BACKUP_CREATED", **{k: manifest[k] for k in
                             ("resource_id", "utc", "pg_dump_exit_code", "encrypted_sha256", "encrypted_bytes")}}))
            return 0
        except Exception:
            pass  # libpq and tooling errors can contain credentials
    print(json.dumps({"status": status, "reason": reason}))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
