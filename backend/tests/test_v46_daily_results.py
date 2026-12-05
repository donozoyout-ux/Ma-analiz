"""V4.6 integration with isolated PostgreSQL and real in-memory R2 readers."""
from datetime import date, datetime, timedelta, timezone
import json
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.jobs.bundesliga_pipeline import PipelineSafetyError
from app.jobs.european_league_r2 import build_day, publish_day, source_for
from app.jobs.v46_daily_results import daily_lock, isolated_url, run
from app.models import ActiveMatch, ActiveStatistic, MatchResult, SystemSetting
from app.storage.r2 import InMemoryObjectStore, parquet_rows

DAY = date(2026, 12, 5)
KICKOFF = datetime(2026, 12, 5, 17, 30, tzinfo=timezone.utc)
AFTER = KICKOFF + timedelta(hours=3)
HOME, AWAY = "Eintracht Frankfurt", "SV Werder Bremen"


@pytest.fixture
def engine():
    value = os.getenv("V46_TEST_DATABASE_URL")
    if not value:
        pytest.skip("Isolated PostgreSQL URL is required")
    url = isolated_url(value)
    schema = "v46_" + uuid4().hex
    admin = create_engine(url)
    with admin.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    try:
        for model in (SystemSetting, ActiveMatch, MatchResult, ActiveStatistic):
            model.__table__.create(engine)
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def fixture(status, seen, score=None):
    return {"provider": "openligadb", "provider_match_id": "83259", "league_id": "de.bl1",
            "season": "2026-2027", "home_team": HOME, "away_team": AWAY, "start_time": KICKOFF,
            "status": status, "score": score, "source_observed_at": seen, "source_sha256": "a" * 64}


def source_archive(score=None, *, home=HOME, away=AWAY):
    store = InMemoryObjectStore()
    pin = source_for("de.bl1", "2026-2027")
    data = [{"id": "openfootball-fixture", "league": pin.league, "season": pin.season,
             "provider": "openfootball", "source_match_id": "round-12|frankfurt|bremen",
             "date": str(DAY), "home_team": home, "away_team": away, "source_url": pin.url,
             "verification": "SOURCE_REPORTED", "status": "FINISHED", "regulation": score}]
    publish_day(store, *build_day(pin, "b" * 64, DAY, data))
    for obj in store.list_objects():
        store._last_modified[obj.key] = AFTER - timedelta(minutes=1)
    return store


def work(engine, rows, at=AFTER, *, source=None, output=None, **settings):
    return run(DAY, engine, source if source is not None else InMemoryObjectStore(),
        settings=Settings(_env_file=None, bundesliga_ingest_enabled=True, **settings),
        output=output if output is not None else InMemoryObjectStore(),
        provider=SimpleNamespace(get_matches=lambda _: rows), clock=lambda: at)


def test_isolated_scope_rejects_remote_and_non_test_database():
    for url in ("postgresql://example.com/live_test", "postgresql://127.0.0.1/live",
                "postgresql://127.0.0.1/local_test?host=example.com"):
        with pytest.raises(PermissionError):
            isolated_url(url)


def test_state_progression_uuid_and_rollback(engine):
    before = KICKOFF - timedelta(minutes=1)
    scheduled = fixture("SCHEDULED", before)
    assert work(engine, [scheduled], before)["status"] == "PENDING"
    with Session(engine) as session:
        original = session.scalar(select(ActiveMatch.id))
        assert session.scalar(select(MatchResult)) is None
    with pytest.raises(PipelineSafetyError, match="SOURCE_STATUS_TIME_CONFLICT"):
        work(engine, [fixture("FINISHED", before, [2, 0])], before)
    live = KICKOFF + timedelta(minutes=20)
    work(engine, [fixture("LIVE", live)], live)
    with Session(engine) as session:
        assert session.scalar(select(ActiveMatch.status)) == "IN_PROGRESS_UNCONFIRMED"
    work(engine, [{**fixture("LIVE", live), "live_verified": True}], live)
    with Session(engine) as session:
        assert session.scalar(select(ActiveMatch.status)) == "LIVE"
    work(engine, [fixture("FINISHED", AFTER, [2, 0])])
    another = {**scheduled, "provider_match_id": "999", "home_team": "Other"}
    with pytest.raises(PipelineSafetyError, match="FINAL_STATUS_REGRESSION"):
        work(engine, [another, scheduled])
    with Session(engine) as session:
        match, = session.scalars(select(ActiveMatch)).all()
        result, = session.scalars(select(MatchResult)).all()
        assert match.id == original and match.status == "FINISHED"
        assert match.source_observed_at == AFTER
        assert result.status == "SOURCE_REPORTED" and result.verified_at is None


@pytest.mark.parametrize(("peer", "wanted"), [
    (None, "FINAL_NOT_INDEPENDENTLY_VERIFIED"), ((1, 3), "FINAL_SCORE_CONFLICT"),
    ((0, 2), "FINAL_NOT_INDEPENDENTLY_VERIFIED"),
])
def test_final_confirmation_fails_closed(engine, peer, wanted):
    source = (InMemoryObjectStore() if peer is None else
              source_archive(list(peer), home=AWAY if peer == (0, 2) else HOME,
                             away=HOME if peer == (0, 2) else AWAY))
    output = InMemoryObjectStore()
    report = work(engine, [fixture("FINISHED", AFTER, [2, 0])], source=source, output=output)
    assert report["finals"][0]["status"] == wanted
    assert not output.list_objects() and not report["analysis_ready"]
    with Session(engine) as session:
        assert session.scalar(select(MatchResult.verified_at)) is None


def test_restart_repairs_memory_archive_and_refuses_manifest_conflict(engine, monkeypatch):
    source = source_archive([2, 0])
    output = InMemoryObjectStore()
    write = output.put_object_if_absent
    final = fixture("FINISHED", AFTER, [2, 0])

    def fail_manifest(key, *args, **kwargs):
        if key.endswith("/manifest.json"):
            raise OSError("fixture interrupted")
        return write(key, *args, **kwargs)

    monkeypatch.setattr(output, "put_object_if_absent", fail_manifest)
    assert work(engine, [final], source=source, output=output)["status"] == "ARCHIVE_READBACK_FAILED"
    assert len(output.list_objects()) == 1
    with Session(engine) as session:
        durable = session.scalar(select(MatchResult))
        before = durable.verification_receipt
        assert durable.status == "FINAL" and len(before["sources"]) == 2
    monkeypatch.setattr(output, "put_object_if_absent", write)
    first = work(engine, [final], source=source, output=output)
    again = work(engine, [{**final, "source_observed_at": AFTER + timedelta(seconds=1)}],
                 AFTER + timedelta(seconds=1), source=source, output=output)
    assert first["status"] == again["status"] == "VERIFIED_IN_MEMORY"
    assert first["archive"] == again["archive"]
    assert first["analysis_ready"] and first["model_status"] == "MODEL_NOT_CALIBRATED"
    assert set(first["field_coverage"].values()) == {"NOT_PROVIDED"}
    assert len(output.list_objects()) == 2
    manifest = json.loads(output.get_object(first["archive"]["manifest_key"]))
    rows = parquet_rows(output.get_object(manifest["parquet_key"]))
    assert len(rows) == manifest["row_count"] == 1
    assert json.loads(rows[0]["verification_receipt"]) == before
    assert rows[0]["home_score"] == 2 and rows[0]["away_score"] == 0
    output.put_object(first["archive"]["manifest_key"], b"corrupt", content_type="application/json")
    assert work(engine, [final], source=source, output=output)["status"] == "ARCHIVE_READBACK_FAILED"
    assert output.get_object(first["archive"]["manifest_key"]) == b"corrupt"


def test_concurrent_run_and_restart_quota(engine):
    with daily_lock(engine, DAY) as first:
        assert first and work(engine, [])["status"] == "ALREADY_RUNNING"
    assert work(engine, [], bundesliga_daily_max_requests=1)["status"] == "PENDING"
    assert work(engine, [], bundesliga_daily_max_requests=1)["status"] == "QUOTA_EXCEEDED"


def test_retention_gate_stops_before_ingest(engine):
    with pytest.raises(PipelineSafetyError, match="auto_retention_delete_enabled"):
        work(engine, [], auto_retention_delete_enabled=True)
    with pytest.raises(PipelineSafetyError, match="operational_delete_enabled"):
        work(engine, [], operational_delete_enabled=True)
    with Session(engine) as session:
        assert session.scalar(select(ActiveMatch)) is None
