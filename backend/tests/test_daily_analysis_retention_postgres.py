"""Read-only retention contract against a dedicated loopback PostgreSQL database."""
import os
from urllib.parse import urlsplit
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema

from app.api.match_center import IndexedHistory
from app.core.config import Settings
from app.db.base import Base
from app.jobs.retention import storage_session
from app.jobs.retention_validation import daily_analysis_plan
from app.models import ActiveMatch, MatchResult, SystemSetting
from app.storage import lifecycle
from app.storage.r2 import InMemoryObjectStore
from test_lifecycle import NOW, fixture as match_fixture


def test_read_only_postgres_retention_requires_daily_snapshot_and_approval():
    url = os.environ.get("DAILY_ANALYSIS_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Dedicated loopback PostgreSQL database was not configured")
    parsed = urlsplit(url)
    assert parsed.scheme == "postgresql+psycopg"
    assert parsed.hostname in {"127.0.0.1", "localhost"} and parsed.path == "/daily_analysis_ci"
    schema = f"analysis_test_{uuid4().hex}"
    base_engine = create_engine(url)
    try:
        with base_engine.begin() as conn:
            assert conn.scalar(text("SELECT current_database()")) == "daily_analysis_ci"
            conn.execute(CreateSchema(schema))
    finally:
        base_engine.dispose()
    scoped = make_url(url).update_query_dict({"options": f"-csearch_path={schema}"})
    settings = Settings(_env_file=None, database_url=scoped.render_as_string(hide_password=False))
    store = InMemoryObjectStore()
    engine = create_engine(scoped)
    try:
        Base.metadata.create_all(engine)
        with Session(engine, expire_on_commit=False) as session:
            match, result = match_fixture(session, source_id=os.urandom(8).hex())
            match_id = match.id
            match.last_updated_at = result.updated_at = NOW - timedelta(hours=49)
            result.provider_result_id = match.provider_match_id
            session.commit()
            assert lifecycle.archive_early(session, store, now=NOW)["records_written"] >= 2

        with storage_session(settings, readonly=True) as session:
            assert session.scalar(text("SHOW transaction_read_only")) == "on"
            index = session.get(SystemSetting, lifecycle.source_index_key(match))
            history = IndexedHistory(session, store=store)
            try:
                assert history.match(index, now=NOW)["storage"] == "R2"
            finally:
                history.close()
            report = daily_analysis_plan(session, store, now=NOW, effective_hours=32)
            candidate = next(row for row in report["matches"] if row["match_id"] == str(match_id))
            assert candidate["action"] == "KEEP"
            assert {"APPROVED_CLEANUP_PLAN_REQUIRED", "DAILY_ANALYSIS_ARCHIVE_NOT_PROVEN",
                    "EFFECTIVE_POLICY_REQUIRES_REVIEW"}.issubset(candidate["reasons"])
            assert "R2_HISTORY_API_READBACK_FAILED" not in candidate["reasons"]
            assert "FINAL_RESULT_NOT_VERIFIED_IN_SQL_AND_HISTORY" not in candidate["reasons"]
            assert report["eligible"] == report["deleted"] == 0
            assert {"job_runs", "archive_jobs", "system_settings", "historical_ingest_days"} <= set(report["protected_tables"])
            assert session.scalar(select(func.count()).select_from(ActiveMatch).where(ActiveMatch.id == match_id)) == 1
            assert session.scalar(select(func.count()).select_from(MatchResult).where(MatchResult.match_id == match_id)) == 1

        with Session(engine) as session:
            with pytest.raises(RuntimeError, match="READ_ONLY_TRANSACTION_REQUIRED"):
                daily_analysis_plan(session, store, now=NOW, effective_hours=48)
    finally:
        engine.dispose()
