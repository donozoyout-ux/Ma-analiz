import json
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from cryptography.exceptions import InvalidTag
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import ActiveMatch, MatchAnalysis, MatchResult, Prediction
from scripts import v4_backup_verify as backup
from scripts import v4_database_preflight as preflight
from scripts import v4_migration_rehearsal as migration
from scripts import v4_restore_rehearsal as recovery

RESOURCE = "dpg-testresource-a"
DATABASE = "synthetic"
URL = "postgresql+psycopg://ledger_test@127.0.0.1:55471/ledger71"
RESTORE_URL = "postgresql+psycopg://ledger_test@127.0.0.1:55471/ma_v4_restore"


def test_identity_requires_exact_service_resource_host_and_database():
    info = {"host": RESOURCE, "dbname": DATABASE}
    def verify(connection, observed=DATABASE, service=preflight.SERVICE_ID):
        return preflight.identity_status(connection, observed, resource_id=RESOURCE,
                                         expected_database=DATABASE, service_id=service)
    assert verify(info) == "DATABASE_IDENTITY_VERIFIED"
    assert verify(info, service=None) == "DATABASE_IDENTITY_UNVERIFIED"
    assert verify({**info, "host": RESOURCE + ".wrong.example"}) == "DATABASE_IDENTITY_MISMATCH"
    assert verify({**info, "port": "5433"}) == "DATABASE_IDENTITY_MISMATCH"
    assert verify(info, observed="different") == "DATABASE_IDENTITY_MISMATCH"


def test_legacy_database_rejected_before_preflight_or_backup(monkeypatch):
    resource = "dpg-dbtlovifngtc739kaf1g-a"
    legacy = "cbcxbcxbcv"
    connection = {"host": resource, "dbname": legacy}
    assert preflight.identity_status(connection, legacy, resource_id=resource,
        expected_database=legacy, service_id=preflight.SERVICE_ID) == "LEGACY_DATABASE_REJECTED"
    monkeypatch.setenv("V4_ATTESTED_RENDER_SERVICE_ID", preflight.SERVICE_ID)
    monkeypatch.setenv("V4_RENDER_SERVICE_DATABASE_URL",
                       f"postgresql://test@{resource}/{legacy}")
    assert preflight.inputs(resource, legacy, resource + ".frankfurt-postgres.render.com")[1] == "LEGACY_DATABASE_REJECTED"



def test_routing_override_and_remote_restore_rejected_before_connect(monkeypatch):
    monkeypatch.setenv("PGHOSTADDR", "127.0.0.2")
    with pytest.raises(ValueError, match="UNSUPPORTED_LIBPQ_ENVIRONMENT"):
        preflight.connect({"host": RESOURCE, "user": "synthetic", "dbname": DATABASE})
    with pytest.raises(ValueError, match="ISOLATED_TARGET_REQUIRED"):
        recovery.isolated({"host": RESOURCE, "port": "55471", "user": "ledger_test", "dbname": "ma_v4_restore"},
                          "ma_v4_restore")


def test_dashboard_control_plane_binding_requires_same_direct_tls_resource(monkeypatch):
    host = RESOURCE + ".frankfurt-postgres.render.com"
    monkeypatch.setenv("V4_ATTESTED_RENDER_SERVICE_ID", preflight.SERVICE_ID)
    monkeypatch.setenv("V4_RENDER_SERVICE_DATABASE_URL", f"postgresql://synthetic@{RESOURCE}/{DATABASE}")
    external = f"postgresql://synthetic@{host}/{DATABASE}"
    monkeypatch.setenv("V4_BACKUP_DATABASE_URL", external + "?sslmode=verify-full")
    info, status = preflight.inputs(RESOURCE, DATABASE, host)
    assert status == "DATABASE_IDENTITY_VERIFIED" and info["host"] == host
    monkeypatch.setenv("V4_BACKUP_DATABASE_URL", external + "?sslmode=require")
    assert preflight.inputs(RESOURCE, DATABASE, host)[1] == "DATABASE_IDENTITY_MISMATCH"
    assert preflight.inputs(RESOURCE, DATABASE, host + ".invalid")[1] == "DATABASE_IDENTITY_MISMATCH"


def test_dump_bytes_and_authenticated_manifest_reject_tampering(tmp_path, monkeypatch):
    class Connection:
        def execute(self, _):
            return self
        def fetchone(self):
            return ("test-snapshot",)
    monkeypatch.setattr(backup, "capture_dump", lambda *_: b"PGDMPsynthetic")
    monkeypatch.setattr(backup, "fingerprint", lambda _: {"row_counts": {"test": 1}})
    key = os.urandom(32)
    backup.create_backup(Connection(), {}, tmp_path, key, resource_id=RESOURCE, scope="ISOLATED")
    assert backup.read_backup(tmp_path, key)[0] == b"PGDMPsynthetic"
    with pytest.raises(FileExistsError):
        backup.create_backup(Connection(), {}, tmp_path, key, resource_id=RESOURCE, scope="ISOLATED")
    path = tmp_path / "backup.manifest.json"
    receipt = json.loads(path.read_bytes())
    receipt["inventory"]["row_counts"]["test"] = 9
    path.write_bytes(backup.encode(receipt))
    with pytest.raises(InvalidTag):
        backup.read_backup(tmp_path, key)


def test_equivalent_postgres_check_deparsing_preserves_schema_fingerprint():
    one = "CHECK (((status)::text = ANY ((ARRAY['A'::character varying, 'B'::character varying])::text[])))"
    two = "CHECK (((status)::text = ANY (ARRAY[('A'::character varying)::text, ('B'::character varying)::text])))"
    assert backup.normalize_constraint(one) == backup.normalize_constraint(two)
    assert backup.normalize_constraint(one) != backup.normalize_constraint(two.replace("'B'", "'C'"))


@pytest.mark.skipif(os.getenv("V4_ISOLATED_MIGRATION_URL") != URL
                    or os.getenv("V4_ISOLATED_RESTORE_URL") != RESTORE_URL,
                    reason="explicit disposable PostgreSQL 18 required")
def test_real_encrypted_dump_restore_and_migration_rehearsal(tmp_path):
    info = preflight.target(URL)
    recovery.isolated(info, "ledger71")
    recovery.isolated(preflight.target(RESTORE_URL), "ma_v4_restore")
    with preflight.connect(info) as conn:
        preflight.begin_read(conn)
        assert not preflight.catalog(conn)[1]
    migration.alembic(URL, "upgrade", preflight.BASE)
    now = datetime.now(timezone.utc)
    key = uuid4()
    engine = create_engine(URL)
    try:
        with Session(engine) as session, session.begin():
            session.add(ActiveMatch(id=key, provider="synthetic", provider_match_id=str(key), league_id="de.bl1",
                                    home_team="Synthetic H", away_team="Synthetic A", start_time=now,
                                    status="FINISHED", expires_at=now + timedelta(days=1)))
            session.flush()
            session.add(MatchResult(match_id=key, provider="synthetic", result_source="synthetic",
                                    home_score=2, away_score=1, status="FINAL", verified_at=now))
            session.add(MatchAnalysis(match_id=key, analysis_timestamp=now, analysis_status="READY", final_decision="PAPER",
                                      model_version="test", feature_version="test", analysis_output="{}"))
            session.add(Prediction(match_id=key, market="1X2", selection="HOME", probability=.5, confidence=.5,
                                   value_score=0, evidence_status="TEST", model_version="test",
                                   analysis_timestamp=now, expires_at=now + timedelta(days=1)))
    finally:
        engine.dispose()
    secret = os.urandom(32)
    with preflight.connect(info) as conn:
        preflight.begin_read(conn)
        backup.create_backup(conn, info, tmp_path, secret, resource_id="isolated-synthetic", scope="ISOLATED")
    restored = recovery.restore(preflight.target(RESTORE_URL), tmp_path, secret)
    assert restored["status"] == "BACKUP_RESTORE_VERIFIED" and restored["alembic"] == [preflight.BASE]
    assert restored["tables"] == 18 and restored["foreign_keys"] > 0
    assert all(restored["row_counts"][table] == 1 for table in preflight.CRITICAL)
    print(json.dumps(restored))
    migrated = migration.rehearse(URL)
    assert migrated["status"] == "V4_MIGRATION_REHEARSAL_PASSED"
    print(json.dumps(migrated))
