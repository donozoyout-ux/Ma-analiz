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

from app.api import match_center
from app.api.daily_fixtures import with_active_fixtures
from app.api.match_center import ISTANBUL, IndexedHistory
from app.core.config import Settings
from app.db.base import Base
from app.jobs.daily_analysis_snapshot import read_snapshot
from app.jobs.daily_analysis_worker import run
from app.jobs.european_league_r2 import source_for
from app.jobs.retention import storage_session
from app.jobs.retention_validation import daily_analysis_plan
from app.models import ActiveMatch, ActiveStatistic, MatchResult, SystemSetting
from app.storage import lifecycle
from app.storage.r2 import InMemoryObjectStore
from test_daily_analysis_worker import DAY, LEAGUE, SEASON, put_day
from test_lifecycle import NOW, fixture as match_fixture


def test_read_only_postgres_retention_requires_daily_snapshot_and_approval(monkeypatch):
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
            match.home_team, match.away_team = "A", "B"
            permit = "https://example.com/verified-technical-data"
            session.add(SystemSetting(key="source-reuse-policy:openligadb", value={
                "approved": True, "provider": "openligadb", "datasets": ["statistics", "analysis_snapshots"],
                "licence": "Technical test licence", "reference": permit, "attribution": "Offline",
            }))
            stamp = result.verified_at + timedelta(minutes=1)
            session.add(ActiveStatistic(
                match_id=match.id, provider=match.provider, provider_match_id=match.provider_match_id,
                provider_statistic_id="corners-offline", name="Corner Kicks", unit="count", period="ftstat",
                home_value=6, away_value=2, observed_at=stamp, verified_at=stamp,
                source_url=permit, licence="Technical test licence", permission_reference=permit,
                expires_at=NOW + timedelta(hours=1),
            ))
            session.commit()
            assert lifecycle.archive_early(session, store, now=NOW)["records_written"] >= 2

        monkeypatch.setattr(match_center, "read_engine", lambda: engine)
        fixture_day = match.start_time.astimezone(ISTANBUL).date()
        bulletin = with_active_fixtures({"failures": [], "matches": [{
            "id": "fixture-test", "league_id": LEAGUE, "season": match.season,
            "home_team": "A", "away_team": "B", "source": "OpenLigaDB",
            "source_match_id": match.provider_match_id, "kickoff_time": match.start_time.isoformat(),
            "status": "FINISHED",
        }]}, fixture_day, NOW)
        assert bulletin["sql_coverage"]["linked_matches"] == 1
        assert bulletin["matches"][0]["sql_match_id"] == str(match_id)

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
            unknown = daily_analysis_plan(session, store, now=NOW, effective_hours=None)
            assert unknown["effective_policy_hours"] is None
            assert "EFFECTIVE_POLICY_NOT_VERIFIED" in unknown["matches"][0]["reasons"]
            assert {"job_runs", "archive_jobs", "system_settings", "historical_ingest_days"} <= set(report["protected_tables"])
            assert session.scalar(select(func.count()).select_from(ActiveMatch).where(ActiveMatch.id == match_id)) == 1
            assert session.scalar(select(func.count()).select_from(MatchResult).where(MatchResult.match_id == match_id)) == 1

            source = InMemoryObjectStore()
            put_day(source, source_for(LEAGUE, SEASON), DAY, [("A", "B", None)])
            output = InMemoryObjectStore()
            assert run(DAY, source, output=output, technical_session=session)["snapshot_readbacks"] == 1
            obj = output.list_objects()[0]
            entry = read_snapshot(output, obj.key, obj.metadata["sha256"])
            fields = entry["analysis"]["report"]["teams"][0]["technical"]["metrics"]
            assert fields["corners_for"] == {"average": 6, "matches": 1}
            assert fields["red_cards"] is None
            assert entry["evidence"]["technical"][0]["provider_statistic_id"] == "corners-offline"

        with Session(engine) as session:
            with pytest.raises(RuntimeError, match="READ_ONLY_TRANSACTION_REQUIRED"):
                daily_analysis_plan(session, store, now=NOW, effective_hours=48)
    finally:
        engine.dispose()
