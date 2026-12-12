"""V6.3: real PostgreSQL retention-policy regression; no production I/O.

Run with DAILY_ANALYSIS_TEST_POSTGRES_URL pointing to a dedicated local
daily_analysis_ci PostgreSQL database. Only a unique disposable schema and
InMemoryObjectStore are used. No live deletion path is invoked.
"""
import os
from datetime import timedelta
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from app.db.base import Base
from app.models import ActiveMatch, MatchResult
from app.storage import lifecycle
from app.storage.r2 import InMemoryObjectStore
from test_lifecycle import NOW, fixture as match_fixture


@pytest.fixture
def isolated_postgres():
    url = os.environ.get("DAILY_ANALYSIS_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Dedicated loopback PostgreSQL database was not configured")
    parsed = urlsplit(url)
    if (parsed.scheme != "postgresql+psycopg"
            or parsed.hostname not in {"127.0.0.1", "localhost"}
            or parsed.path != "/daily_analysis_ci" or parsed.query
            or parsed.fragment):
        pytest.fail("Dedicated loopback PostgreSQL URL required")
    schema = "v63_test_" + uuid4().hex
    admin = create_engine(url, hide_parameters=True)
    scoped = None
    created = False
    try:
        with admin.begin() as conn:
            assert conn.scalar(text("SELECT current_database()")) == "daily_analysis_ci"
            conn.execute(CreateSchema(schema))
        created = True
        scoped_url = make_url(url).update_query_dict(
            {"options": f"-csearch_path={schema}"}
        )
        scoped = create_engine(scoped_url, hide_parameters=True)
        with scoped.begin() as conn:
            assert conn.scalar(text("SELECT current_schema()")) == schema
            Base.metadata.create_all(conn)
        with Session(scoped, expire_on_commit=False) as session:
            yield session
    finally:
        if scoped is not None:
            scoped.dispose()
        try:
            if created:
                with admin.begin() as conn:
                    conn.execute(DropSchema(schema, cascade=True))
        finally:
            admin.dispose()


def eligible(report):
    return sum(row["eligible"] for row in report["datasets"].values())


def test_v63_automatic_retention_preserves_48h_floor_and_archive_guard(isolated_postgres):
    session = isolated_postgres
    store = InMemoryObjectStore()
    source_id = "v63-" + uuid4().hex
    match, result = match_fixture(session, hours=34, source_id=source_id)
    result.provider_result_id = source_id
    result.verified_at = NOW - timedelta(hours=33)
    result.updated_at = result.verified_at
    match.last_updated_at = result.verified_at
    session.commit()

    before, _ = lifecycle.plan(session, store, now=NOW, hours=32)
    assert eligible(before) == 0
    assert lifecycle.archive_early(session, store, now=NOW)["records_written"] == 2
    preview, _ = lifecycle.plan(session, store, now=NOW, hours=32)
    assert eligible(preview) == 2

    # The workflow can supply 32, but the current auto policy enforces 48.
    protected = lifecycle.automatic(session, store, enabled=False, now=NOW, hours=32)
    assert protected["policy_hours"] == 48
    assert protected["LIVE_DELETE"] == "NOT_RUN"
    assert protected["deleted"] == eligible(protected) == 0
    assert any("WITHIN_RETENTION_WINDOW" in row["reasons"] for row in protected["records"])

    later = NOW + timedelta(hours=16)
    ready = lifecycle.automatic(session, store, enabled=False, now=later, hours=32)
    assert ready["policy_hours"] == 48
    assert eligible(ready) == 2
    assert ready["deleted"] == 0

    # Corrupt only the fake archive. Even an overdue match must be retained.
    key = ready["records"][0]["archive_key"]
    store.put_object(key, b"corrupt test data", content_type="application/octet-stream")
    blocked = lifecycle.automatic(session, store, enabled=False, now=later, hours=32)
    assert eligible(blocked) == blocked["deleted"] == 0
    assert any("ARCHIVE_READBACK_FAILED" in row["reasons"] for row in blocked["records"])
    assert session.scalar(select(func.count()).select_from(ActiveMatch)) == 1
    assert session.scalar(select(func.count()).select_from(MatchResult)) == 1
