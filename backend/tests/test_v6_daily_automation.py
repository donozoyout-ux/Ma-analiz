from datetime import datetime, timedelta, timezone
import json
import os
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema

from app.archive import v6_daily_records as records
from app.jobs import v6_daily_ops as ops
from app.jobs.v6_prediction_ledger import canonical
from app.models import ActiveMatch, JobRun, MatchResult
from app.storage.r2 import InMemoryObjectStore, R2ObjectStore
from types import SimpleNamespace

NOW = datetime(2026, 12, 12, 18, 0, tzinfo=timezone.utc)


def item(now=NOW, *, native="42", starts_in=-3, status="FINISHED", score=(0, 0), league="de.bl1"):
    kickoff = now + timedelta(hours=starts_in)
    return {
        "id": f"openligadb:{native}", "native": native, "date": kickoff.astimezone(ops.ISTANBUL).date().isoformat(),
        "league": league, "league_name": league, "season": "2026-2027", "home_team": "Home", "away_team": "Away",
        "kickoff": kickoff.isoformat(), "observed_at": now.isoformat(), "status": status,
        "score": score, "half_time": (0, 0), "licence": ops.LICENCE,
        "source_url": "https://api.openligadb.de/getmatchdata/bl1/2026",
    }


def corroborator(monkeypatch, fixture, score=(0, 0)):
    row = {**fixture, "regulation": score}
    monkeypatch.setattr(ops, "approved_catalog", lambda _: ({"raw_sha256": "b" * 64}, [row]))


def test_final_requires_independent_scope_and_reports_missing(monkeypatch):
    fixture = item()
    corroborator(monkeypatch, fixture)
    final, reason = ops.final_candidate(fixture, NOW)
    assert reason is None and final["score"] == final["half_time"] == [0, 0]
    assert all(final[k] is None for k in ("corners", "red_cards", "referee"))
    assert ops.final_candidate({**fixture, "score": None}, NOW)[1] == "EXPLICIT_FINAL_REQUIRED"
    assert ops.final_candidate({**fixture, "league": "uefa.cl"}, NOW)[1] == "INDEPENDENT_REGULATION_SOURCE_MISSING"
    corroborator(monkeypatch, fixture, score=(1, 0))
    assert ops.final_candidate(fixture, NOW)[1] == "FINAL_SCORE_CONFLICT"


def test_archive_readback_hash_and_replay(monkeypatch):
    store = InMemoryObjectStore()
    fixture = item()
    corroborator(monkeypatch, fixture)
    final, _ = ops.final_candidate(fixture, NOW)
    manifest = records.archive_final(store, final)
    count = len(store.list_objects())
    assert records.archive_final(store, {**final, "verified_at": (NOW + timedelta(minutes=1)).isoformat()}) == manifest
    assert len(store.list_objects()) == count == 3
    row = ops.find_archive(store, manifest)
    assert row["score"] == [0, 0] and row["home_red_cards"] is None
    assert row["home_half_time"] == 0
    meta = store.head_object(manifest["key"]).metadata
    store.put_object(manifest["key"], b"corrupt", content_type="application/vnd.apache.parquet", metadata=meta)
    with pytest.raises(ValueError, match="RECORD_HASH|FINAL_PARQUET"):
        records.archive_final(store, final)


def test_partial_archive_resume_and_strict_prematch_performance(monkeypatch):
    store = InMemoryObjectStore()
    start = datetime.now(timezone.utc)
    fixture = item(start, starts_in=3, status="SCHEDULED", score=None)
    analysis = {"model_cutoff": fixture["date"], "hybrid": {
        "1X2": {"model": "POISSON", "probabilities": [0.2, 0.7, 0.1]},
        "RED_CARDS_OVER_0.5": {"model": "POISSON", "probabilities": [0.9, 0.1]},
    }}
    gate = {"strict_as_of": True, "publishable": True, "markets": {
        market: {"decision": "PUBLICATION_APPROVED", "selected_for_preview": "POISSON"}
        for market in analysis["hybrid"]
    }}
    assert records.capture_prediction(store, fixture, analysis, {}, "a"*64, now=start) == "STRICT_MODEL_GATE_CLOSED"
    assert records.capture_prediction(store, fixture, analysis, gate, "a"*64, now=start) == "VERIFIED_PREMATCH"
    assert records.capture_prediction(store, fixture, analysis, gate, "a"*64, now=start+timedelta(hours=4)) == "KICKOFF_UNPROVEN_OR_PASSED"
    observed = start + timedelta(hours=6)
    complete = {**fixture, "observed_at": observed.isoformat(), "score": (0, 0), "status": "FINISHED"}
    corroborator(monkeypatch, complete)
    final, _ = ops.final_candidate(complete, observed)
    original = store.put_object_if_absent
    def interrupt(key, body, **kwargs):
        if "/archive/" in key and key.endswith(".json"):
            raise TimeoutError("interruption before manifest")
        return original(key, body, **kwargs)
    monkeypatch.setattr(store, "put_object_if_absent", interrupt)
    with pytest.raises(TimeoutError):
        records.archive_final(store, final)
    monkeypatch.setattr(store, "put_object_if_absent", original)
    assert records.settle_prediction(store, ops.find_archive(store, records.archive_final(store, final)))
    settlement, _ = records.read_checked(store, records.fixture_path("settlements", fixture["date"], fixture["id"]))
    scores = records.performance([json.loads(settlement)], datetime.fromisoformat(fixture["date"]).date())
    for window in ("7", "30", "90"):
        assert scores[window]["markets"]["1X2:POISSON"]["accuracy"] == 1
        assert scores[window]["unscored_markets"] == 1


def test_quota_and_production_gates(monkeypatch):
    day = NOW.astimezone(ops.ISTANBUL).date()
    partial = {"day": day.isoformat(), "licence": ops.LICENCE, "licence_url": ops.LICENCE_URL,
               "source": "OpenLigaDB", "matches": [],
               "failures": [{"league_id": "uefa.cl", "reason": "SOURCE_RATE_LIMITED"}]}
    fixtures, issues, quotas, _ = ops.collect(InMemoryObjectStore(), day, NOW, bulletin_loader=lambda _: partial,
             domestic_loader=lambda *a, **kw: {"season": "2026-2027", "matches": [], "blocked_leagues": [], "failures": []})
    assert not fixtures and quotas["throttled_sources"] == ["uefa.cl"]
    assert {i["league_id"] for i in issues} >= {"pt.1", "nl.1", "sco.1"}
    monkeypatch.delenv("V6_DAILY_AUTOMATION_ENABLED", raising=False)
    with pytest.raises(PermissionError, match="WRITE_GATES_CLOSED"):
        ops.worker_config()
    monkeypatch.setenv("V6_DAILY_AUTOMATION_ENABLED", "1")
    monkeypatch.setenv("OPERATIONAL_DELETE_ENABLED", "true")
    ops.get_settings.cache_clear()
    try:
        with pytest.raises(PermissionError, match="WRITE_GATES_CLOSED"):
            ops.worker_config()
    finally:
        monkeypatch.delenv("OPERATIONAL_DELETE_ENABLED", raising=False)
        ops.get_settings.cache_clear()


def isolated_backends():
    database = os.getenv("V6_TEST_DATABASE_URL")
    endpoint = os.getenv("V6_TEST_S3_ENDPOINT")
    if not database or not endpoint:
        pytest.skip("Isolated PostgreSQL and S3 endpoints not supplied")
    sql, s3 = urlsplit(database), urlsplit(endpoint)
    if sql.hostname not in ("127.0.0.1", "localhost") or sql.path != "/v6_daily_test" or s3.hostname not in ("127.0.0.1", "localhost"):
        pytest.fail("V6 integration test requires disposable local endpoints")
    schema = "v6_daily_test_" + uuid4().hex
    admin = create_engine(database)
    try:
        with admin.begin() as conn:
            conn.execute(CreateSchema(schema))
    finally:
        admin.dispose()
    engine = create_engine(database, connect_args={"options": f"-c search_path={schema}"})
    ActiveMatch.metadata.create_all(engine)
    settings = SimpleNamespace(r2_configured=True, r2_endpoint=endpoint, r2_region="us-east-1",
                               r2_bucket="v6-daily-isolated-" + uuid4().hex[:12],
                        r2_access_key_id="v6isolated", r2_secret_access_key="v6localtest")
    store = R2ObjectStore(settings=settings)
    store.client.create_bucket(Bucket=store.bucket)
    return engine, store


def test_postgres_and_s3_retries_lock_quarantine_and_no_delete(monkeypatch):
    engine, store = isolated_backends()
    try:
        fixture = item(native=str(uuid4().int)[:12])
        malformed = {**item(native=str(uuid4().int)[:12], score=None), "home_team": "Other Home"}
        corroborator(monkeypatch, fixture)

        def result_runner(session, target, phase, now):
            return ops.process(session, target, phase, now,
                               collector=lambda *a: ([fixture, malformed], [], {"r2_calls": 0}, []),
                               current_clock=lambda: now)

        run_id = uuid4().hex[:12]
        with engine.connect() as conn:
            conn.execute(text("SELECT pg_advisory_lock(:key)"), {"key": ops.LOCK_ID})
            assert ops.execute(engine, store, "tick", run_id)["reason"] == "ALREADY_RUNNING"
            conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": ops.LOCK_ID})
        first = ops.execute(engine, store, "tick", run_id, runner=result_runner, current_clock=lambda: NOW)
        assert first["verified_archives"] == 1 and first["final_holds"] == {"EXPLICIT_FINAL_REQUIRED": 1}
        assert first["pending_final_verification"] == 1 and first["daily_predictions"] == 0
        assert ops.execute(engine, store, "tick", run_id)["reason"] == "ALREADY_COMPLETED"
        assert ops.execute(engine, store, "tick", run_id+"-retry", runner=result_runner,
                           current_clock=lambda: NOW + timedelta(minutes=10))["verified_archives"] == 1
        with Session(engine) as session:
            matches = session.scalars(select(ActiveMatch).where(
                ActiveMatch.provider_match_id.in_([fixture["native"], malformed["native"]]))).all()
            assert len(matches) == 2
            assert all(m.expires_at - m.start_time == timedelta(hours=32) for m in matches)
            assert session.scalar(select(func.count()).select_from(MatchResult).where(
                MatchResult.match_id.in_([m.id for m in matches]))) == 1
        with pytest.raises(RuntimeError):
            ops.execute(engine, store, "report", run_id+"-fail",
                        runner=lambda *a: (_ for _ in ()).throw(RuntimeError("stopped")), current_clock=lambda: NOW)
        report = ops.execute(engine, store, "report", run_id+"-fail",
                             current_clock=lambda: NOW + timedelta(hours=32))
        assert report["records_deleted"] == 0
        assert [c["fixture_id"] for c in report["retention_candidates"]] == [fixture["id"]]
        assert report["retention_candidates"][0]["action"] == "KEEP"
        with Session(engine) as session:
            assert session.scalar(select(func.count()).select_from(ActiveMatch).where(
                ActiveMatch.provider_match_id.in_([fixture["native"], malformed["native"]]))) == 2
            assert session.scalar(select(JobRun.status).where(
                JobRun.idempotency_key == f"v6_daily_report:{run_id}-fail")) == "SUCCESS"
        assert len(store.list_objects(f"{records.ROOT}archive/")) == 2
        assert len(store.list_objects(f"{records.ROOT}quarantine/")) == 1
    finally:
        engine.dispose()
        store.client.close()


def test_verified_overlays_preserve_original_arbitrary_conflicts():
    from app.archive.v6_production import merge, project

    fixture = item()
    baseline = project({**fixture, "home_score": 0, "away_score": 0}, "CC0_PACKAGE")
    overlay = project({**fixture, "regulation": (1, 0)}, "V6_VERIFIED_FINAL")
    rows, duplicates, conflicts = merge([baseline, overlay], protected=1)
    assert rows == [baseline] and duplicates == conflicts == 1


def test_status_route_distinguishes_no_runs_from_storage_failure(monkeypatch):
    from fastapi.testclient import TestClient
    from app.api import v6_daily_status
    from app.main import app
    from sqlalchemy.exc import OperationalError

    class EmptySession:
        def scalars(self, *_):
            return self
        def all(self):
            return []
        def scalar(self, *_):
            return None

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("MA_ANALIZ_WEB_READ_ONLY", "true")
    monkeypatch.setenv("V6_READ_ONLY_ENABLED", "1")
    ops.get_settings.cache_clear()
    v6_daily_status.CACHE.clear()
    try:
        monkeypatch.setattr(v6_daily_status, "read_db", lambda: iter_session(EmptySession()))
        with TestClient(app) as client:
            response = client.get("/api/v1/v6-daily-status")
            assert response.status_code == 200 and response.json()["status"] == "NO_RUNS_RECORDED"
            v6_daily_status.CACHE.clear()
            def fail():
                raise OperationalError("isolated", {}, RuntimeError("unavailable"))
                yield
            monkeypatch.setattr(v6_daily_status, "read_db", fail)
            assert client.get("/api/v1/v6-daily-status").json()["status"] == "OPERATIONS_SQL_UNAVAILABLE"
    finally:
        ops.get_settings.cache_clear()
        v6_daily_status.CACHE.clear()


def iter_session(session):
    yield session


@pytest.mark.parametrize("include_overlay", [False, True])
def test_archive_load_reports_the_combined_rows(monkeypatch, include_overlay):
    from types import SimpleNamespace

    from app.archive import v6_production

    fixture = item()
    base = v6_production.project({**fixture, "home_score": 0, "away_score": 0}, "CC0_PACKAGE")
    manifest = "v6-daily/archive/season=2026-2027/league=de.bl1/date=2026-12-13/a.json"
    store = SimpleNamespace(
        bucket=v6_production.BUCKET,
        client=SimpleNamespace(close=lambda: None),
        list_objects=lambda prefix: [SimpleNamespace(key=manifest)] if include_overlay and manifest.startswith(prefix) else [],
    )
    monkeypatch.setattr(v6_production, "ArchiveStore", lambda **_: store)
    monkeypatch.setattr(v6_production.v6_cc0, "read_objects", lambda *args, **kw: [base])
    monkeypatch.setattr(v6_production, "_existing", lambda *args: ([], 0))
    monkeypatch.setattr(v6_production, "read_final", lambda *args: {
        **fixture, "date": "2026-12-13", "score": [1, 0], "verified_at": NOW.isoformat(),
    })
    rows, receipt = v6_production.load_archive()
    assert len(rows) == 1 + include_overlay
    assert receipt["cc0_rows"] == 1
    assert receipt["sources"]["CC0_PACKAGE"] == 1
    assert receipt["sources"].get("V6_VERIFIED_FINAL", 0) == include_overlay
