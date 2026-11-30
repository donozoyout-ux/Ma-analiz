# V4 production database preflight — 2026-11-30 (read-only)

**Status: BLOCKED — DO NOT RUN MIGRATIONS OR DEPLOY V4 YET.**

## Evidence collected

- Render service: `srv-dbu6sc0jo6nc738c8dqg` (`Ma-analiz-2`), deploy branch `codex/render-single-service`, automatic deployments **off**.
- One available Render PostgreSQL candidate: `dpg-dbtlovifngtc739kaf1g-a` (`cbcxbcxbcv`), PostgreSQL **18.6**, Free plan, expiring **2026-12-16** (Render API).
- Render read-only SQL: `alembic_version = 0010_active_statistics`; 18 public base tables; 11 `active_matches`, 11 `match_results`, 0 legacy `predictions`; approximately 8.99 MB.
- V4 relations `prediction_publications`, `prediction_evidence`, `prediction_settlements`, and `daily_prediction_v3_ledger`: **ABSENT**.
- Roles matching `ma_ledger_%`: **ABSENT**.
- Connected query user is not superuser but has `CREATE` privileges on `public` and the database. **Not** an appropriate role for a least-privilege production ledger reader or writer.
- Three other PostgreSQL instances in the workspace were suspended at inspection time.
- **Blocking inconsistency:** `backend/app/jobs/production_readiness.py::_database_identity` explicitly treats database names beginning `cb` as legacy targets and rejects them. This database must not be assumed to be the correct web-service target simply because the Alembic version and table names match.
- The Render connector in this session does not expose a safe read endpoint for the web-service environment variables. No independent `DATABASE_URL` to PostgreSQL resource identity confirmation was performed.
- No downloadable backup was produced and no isolated restore test was performed; Render Free Postgres has neither managed PITR nor Render-created logical backups. See https://render.com/docs/postgresql-backups and https://render.com/docs/free.
- No production SQL writes, role changes, R2 modifications, backup, restore, migration, merger or deploy performed by this preflight.

## Gate A — independently prove the target identity (operator, inside Render)

1. Open the **Ma-analiz-2** service and inspect **Environment > DATABASE_URL**, without copying the secret into a chat, PR, log, screenshot or command line.
2. Open the intended Render Postgres resource. Compare the web-service URL host, port, database and resource association to that Postgres resource's internal connection details. Do not use table names or Alembic head as the sole match evidence.
3. Confirm service and PostgreSQL belong to the intended same environment and region, and that the role has the intended access. Record only the Postgres **resource ID** and a PASS/FAIL verdict in the PR.
4. Resolve the existing `production_readiness.py` legacy-target guard **before** changing any DB. Do not weaken or bypass the guard as a workaround. If `cbcxbcxbcv` is genuinely a legacy database, select the correct target or design a separately approved cutover.
5. Do not set `SYSTEM_EXPECTED_DATABASE_FINGERPRINT` from a first-observed or guessed fingerprint. The authenticated diagnostics route can verify a known, independently established intended target, not establish it by itself.

## Gate B — obtain and test an off-instance backup (operator)

These commands are **examples**, not commands run by this review. Execute only after Gate A passes. Install PostgreSQL 18 client utilities and use restricted `PGSERVICEFILE` / `PGPASSFILE` configuration (avoid connection URIs containing passwords on CLI or in environment logging). Keep every output **outside the Git repository and public GitHub Actions artifacts**.

```bash
umask 077
pg_dump --dbname="service=verified_source" --format=custom --no-password --file="before-v4.dump"
pg_restore --list "before-v4.dump" > "before-v4.contents.txt"
sha256sum "before-v4.dump" > "before-v4.dump.sha256"
sha256sum --check "before-v4.dump.sha256"
```

- Check command exit status, file non-zero size, UTC timestamp, checksums, and protected/encrypted off-instance storage.
- `pg_dump` does **not** include global roles. Capture the required role/grant definitions separately via an approved DBA process; no secrets in manifests.
- Restore into a separately provisioned **isolated** test database. Independently establish it is NOT the source, NOT the web-service target and is disposable.

```bash
pg_restore --dbname="service=isolated_restore" --exit-on-error --single-transaction --no-owner --no-privileges "before-v4.dump"
```

- Compare Alembic version and a selected per-table row-count manifest against a read-only snapshot of the source, while allowing for changes occurring after backup capture.
- Verify representative data and schema; clean up only the isolated disposable target after evidence is recorded.
- A `pg_restore --list` success alone is **not** a restore test.

## Gate C — approval boundary

Only after Gates A and B, plus explicit DBA review and privilege separation, should production migration `0010→0011→0012→0013` be proposed for a separate authorization. Disable writers for a controlled window; prove isolated PG 18 compatibility and rollback; take a fresh backup. The V4 reader can be configured **only after** migration and distinct least-privilege roles. Recording/publication/result verification and live automation remain OFF until independent kickoff, public delivery and result evidence are approved and rehearsed on one match.

**Review status:** PR #98 remains draft. The production service continues to run V3; no migration or deployment was authorized by this report.

## Rehearsal tools

Run the modules from `backend`. Supply the expected resource ID and logical
database name from separate Render resource metadata. In a supported Render
runtime, use the environment inherited from that service. The check binds the
service ID, exact Render internal hostname and port, and connected database.
It never prints a DSN. The existing legacy-target guard remains in place.

```bash
python -m scripts.v4_database_preflight --resource-id "$RESOURCE_ID" --expected-database "$EXPECTED_DATABASE"
```

Render Free web services have no shell or SSH. An authorized Dashboard operator
can use a restricted off-instance host without changing the service. Privately
load the actual service URL into `V4_RENDER_SERVICE_DATABASE_URL` and the direct
database URL into `V4_BACKUP_DATABASE_URL`, with `sslmode=verify-full`. Privately
attest the observed service ID via `V4_ATTESTED_RENDER_SERVICE_ID`. Pass the
external hostname obtained independently from the database resource via
`--external-host` to both commands. This mode verifies the two URL targets and
the queried database, and depends on the authorized operator obtaining those
values from the two actual Dashboard resources.

For an authorized production export, use direct service connectivity and
matching PostgreSQL client tools. Provision a **separate durable, access-restricted
backup mount** and a dedicated 32-byte AES key file under a separate restricted
location. The host operator must verify the mount and set
`V4_APPROVED_BACKUP_RESOURCE_ID`. The tool validates file permissions, refuses an
existing nonempty directory, stores only encrypted dump bytes and authenticates
the manifest. Keep the key in a separate secret store. The storage approval
variable is an operator acknowledgment, and does not prove the mount is durable.

```bash
python -m scripts.v4_backup_verify --resource-id "$RESOURCE_ID" --expected-database "$EXPECTED_DATABASE" \
  --directory "$RESTRICTED_BACKUP_DIR" --key-file "$KEY_FILE" --execute
```

`v4_restore_rehearsal` and `v4_migration_rehearsal` require explicit
`--execute`, a separate loopback database, PostgreSQL 18 and an isolated server
marker. Restore authenticates the archive before writing and compares an actual
restore against the backup's single-snapshot inventory. The GitHub workflow uses
only synthetic match, result, analysis and prediction rows. Its success does not
establish a recoverable production backup. Run the same restore check against
the actual encrypted production archive only in an approved isolated environment.
