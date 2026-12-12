from collections import Counter
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import create_engine, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from app.archive import v6_daily as archive, v6_production
from app.db.v6_daily import fixture_batches, matches, predictions, runs
from app.jobs import v6_daily_worker as worker
from app.jobs.v6_store import performance, record_prediction, settle, upsert_observations, verify_openfootball
from app.providers.v6_daily import BZZ, ISTANBUL, Sources, observation
from app.providers.v6_openfootball import Pin, parse
from app.storage.r2 import R2ObjectStore
from migrations.controlled.v6_daily import install


@pytest.fixture
def engine():
    url = os.getenv("V6_DAILY_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("V6_DAILY_TEST_POSTGRES_URL is required for PostgreSQL integration")
    db = create_engine(url, hide_parameters=True)
    assert db.url.host in {"127.0.0.1", "localhost"}
    assert db.url.database.endswith("_test")
    schema = f"v6_test_{uuid4().hex}"
    with db.begin() as conn:
        conn.exec_driver_sql(f"CREATE SCHEMA {schema}")
    scoped = create_engine(url, hide_parameters=True, connect_args={"options": f"-c search_path={schema}"})
    try:
        with scoped.begin() as conn:
            assert install(conn) == "INSTALLED"
            assert install(conn) == "ALREADY_INSTALLED"
        yield scoped
    finally:
        scoped.dispose()
        with db.begin() as conn:
            conn.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")
        db.dispose()


@pytest.fixture
def s3():
    server = pytest.importorskip("moto.server").ThreadedMotoServer(ip_address="127.0.0.1", port=0, verbose=False)
    server.start()
    host, port = server.get_host_and_port()
    config = SimpleNamespace(r2_configured=True, r2_endpoint=f"http://{host}:{port}", r2_region="us-east-1",
                             r2_access_key_id="test", r2_secret_access_key="test", r2_bucket=f"v6-daily-test-{uuid4().hex}")
    store = R2ObjectStore(settings=config)
    try:
        store.client.create_bucket(Bucket=store.bucket)
        yield store
    finally:
        store.client.close()
        server.stop()


def fixture(source, kickoff, *, full=None, source_id=10, league="en.pl", state=None):
    names = ("FC Liverpool", "Brentford F.C.") if source == "openligadb" else ("Liverpool FC", "Brentford")
    return observation(source, league, source_id, kickoff, *names,
                       state or ("REPORTED_FINAL" if full is not None else "SCHEDULED"),
                       full, [0, 0] if full is not None else None,
                       url=f"https://example.test/{source}/{source_id}")


def query_match(db):
    return db.execute(select(matches)).mappings().one()


def test_postgres_dedup_reschedule_verify_quarantine(engine):
    now = datetime.now(timezone.utc)
    kickoff = now + timedelta(minutes=30)
    observations = [fixture("bzzoiro", kickoff), fixture("openligadb", kickoff)]
    with engine.begin() as db:
        upsert_observations(db, observations, now=now)
        first = query_match(db)
        upsert_observations(db, observations, now=now + timedelta(minutes=1))
        second = query_match(db)
        assert first["id"] == second["id"]
        assert second["first_seen"] == now
        assert second["last_seen"] == now + timedelta(minutes=1)
        upsert_observations(db, [fixture("bzzoiro", kickoff + timedelta(minutes=5))], now=now + timedelta(minutes=2))
        assert query_match(db)["kickoff"] == kickoff + timedelta(minutes=5)
        after = now + timedelta(hours=3)
        upsert_observations(db, [fixture("bzzoiro", kickoff, full=[0, 0])], now=after)
        assert query_match(db)["status"] == "PENDING_FINAL"
        assert query_match(db)["statistics"]["home_corners"] is None
        upsert_observations(db, [fixture("openligadb", kickoff, full=[0, 0])], now=after)
        assert query_match(db)["status"] == "VERIFIED_FINAL"
        assert query_match(db)["final"]["half_time"] == [0, 0]
        upsert_observations(db, observations, now=after)
        assert query_match(db)["final"]["score"] == [0, 0]
        assert not query_match(db)["quarantine"]
        upsert_observations(db, [fixture("bzzoiro", kickoff, full=[3, 1])], now=after)
        assert query_match(db)["final"]["score"] == [0, 0]
        assert query_match(db)["quarantine"]["reason"] == "SOURCE_CHANGED_FINAL_SCORE"


def test_first_conflicting_full_time_never_verifies(engine):
    now = datetime.now(timezone.utc)
    kickoff = now - timedelta(hours=3)
    with engine.begin() as db:
        upsert_observations(db, [fixture("bzzoiro", kickoff, full=[2, 1]),
                                 fixture("openligadb", kickoff, full=[2, 0])], now=now)
        assert query_match(db)["final"] is None
        assert query_match(db)["quarantine"]["reason"] == "CROSS_SOURCE_SCORE_CONFLICT"


def test_unverified_final_collects_technical_without_settling(engine):
    now = datetime.now(timezone.utc)
    kickoff = now - timedelta(hours=3)
    with engine.begin() as db:
        upsert_observations(db, [fixture("bzzoiro", kickoff)], now=now)
        with pytest.raises(DBAPIError, match="V6_PREDICTION_KICKOFF_OR_STATUS"), db.begin_nested():
            record_prediction(db, query_match(db), model="past", data_sha256="b" * 64,
                              cutoff=now.astimezone(ISTANBUL).date(),
                              output={"1X2": [0.2, 0.6, 0.2]}, sufficiency={})
        upsert_observations(db, [fixture("bzzoiro", kickoff, full=[2, 0])], now=now)
    sources = SimpleNamespace(technical=lambda item: {"home_corners": 0}, technical_errors=Counter())
    with engine.connect() as db:
        result = worker.finalize_matches(db, sources, now)
        assert result["enriched"] == 1 and result["settled_markets"] == 0
        assert worker.finalize_matches(db, sources, now)["enriched"] == 0
        with db.begin():
            row = query_match(db)
            assert row["status"] == "PENDING_FINAL" and row["final"] is None
            assert row["statistics"]["home_corners"] == 0 and row["statistics"]["away_corners"] is None


def test_ledger_immutable_settlement_and_retention_readback(engine, s3):
    now = datetime.now(timezone.utc)
    kickoff = now + timedelta(hours=1)
    cutoff = now.astimezone(ISTANBUL).date()
    output = {"1X2": [0.2, 0.6, 0.2], "OVER_2_5": [0.8, 0.2], "BTTS": [0.8, 0.2],
              "CORNERS_OVER_9.5": [0.8, 0.2], "YELLOW_CARDS_OVER_3.5": [0.8, 0.2],
              "RED_CARDS_OVER_0.5": [0.8, 0.2]}
    advanced = kickoff + timedelta(hours=40)
    with engine.begin() as db:
        upsert_observations(db, [fixture("bzzoiro", kickoff)], now=now)
        row = query_match(db)
        for expected in (True, False):
            assert record_prediction(db, row, model="experimental-test", data_sha256="a" * 64,
                                     cutoff=cutoff, output=output, sufficiency={}) is expected
        with pytest.raises(DBAPIError, match="V6_PREDICTION_IMMUTABLE"), db.begin_nested():
            db.execute(update(predictions).values(publishable=True))
        with pytest.raises(DBAPIError, match="V6_PREDICTION_IMMUTABLE"), db.begin_nested():
            db.execute(predictions.delete())
        upsert_observations(db, [fixture(s, kickoff, full=[0, 0]) for s in ("bzzoiro", "openligadb")],
                            now=kickoff + timedelta(hours=2))
        row = query_match(db)
        with pytest.raises(DBAPIError, match="V6_PREDICTION_KICKOFF_OR_STATUS"), db.begin_nested():
            record_prediction(db, row, model="bad", data_sha256="b" * 64, cutoff=cutoff, output=output, sufficiency={})
        stats = {**row["statistics"], "home_corners": 0, "away_corners": 4, "home_yellow_cards": 0,
                 "away_yellow_cards": 0}
        db.execute(update(matches).where(matches.c.id == row["id"]).values(statistics=stats))
        assert settle(db, query_match(db)) == 5
        assert settle(db, query_match(db)) == 0
        measured, = performance(db, now, advanced)
        assert measured["publishable"] is False
        assert measured["markets"]["1X2"]["accuracy"] == 1
        assert measured["markets"]["CORNERS_OVER_9.5"]["brier"] == pytest.approx(0.04)
        assert measured["markets"]["BTTS"]["log_loss"] == pytest.approx(0.223144)
        assert measured["markets"]["YELLOW_CARDS_OVER_3.5"]["matches"] == 1
        assert "RED_CARDS_OVER_0.5" not in measured["markets"]
    with engine.connect() as db:
        assert worker.archive_matches(db, s3, advanced)["archived"] == 1
        assert worker.archive_matches(db, s3, advanced)["archived"] == 0
        assert worker.retention_plan(db, s3, advanced)["eligible"] == [row["id"]]
    archived, = list(archive.read_daily(s3))
    assert archived["home_corners"] == 0
    assert archived["home_red_cards"] is None
    assert len(s3.list_objects(archive.PREFIX)) == 2
    with engine.begin() as db:
        expected = query_match(db)
    marker = expected["archive"]["manifest_key"]
    payload_key = archive.check_payload(s3, marker)[1]["key"]
    with pytest.raises(FileExistsError):
        s3.put_object_if_absent(payload_key, b"unexpected", content_type="application/octet-stream")
    assert archive.publish(s3, expected, now=advanced + timedelta(hours=1))["archived_at"] == expected["archive"]["archived_at"]
    s3.put_object(payload_key, b"wrong hash", content_type="application/octet-stream")
    with engine.connect() as db:
        plan = worker.retention_plan(db, s3, advanced)
        assert plan["deleted"] == 0 and plan["eligible"] == []
        assert plan["held"] == {"ARCHIVE_READBACK_OR_HASH_FAILED": 1}


def test_archive_marker_retry_and_production_reader(engine, s3, monkeypatch):
    now = datetime.now(timezone.utc)
    kickoff = now - timedelta(hours=10)
    with engine.begin() as db:
        upsert_observations(db, [fixture(s, kickoff, full=[1, 0]) for s in ("bzzoiro", "openligadb")], now=now)
    real_put = s3.put_object_if_absent

    def lose_marker(key, *args, **kwargs):
        if key.endswith("manifest.json"):
            raise OSError("network")
        return real_put(key, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(s3, "put_object_if_absent", lose_marker)
        with engine.connect() as db:
            assert worker.archive_matches(db, s3, now)["failed"] == 1
            with db.begin():
                assert query_match(db)["archive_pending"]
    assert not list(archive.read_daily(s3))
    with engine.connect() as db:
        assert worker.archive_matches(db, s3, now)["archived"] == 1

    monkeypatch.setattr(v6_production, "ArchiveStore", lambda **kw: s3)
    monkeypatch.setattr(v6_production, "BUCKET", s3.bucket)
    base = {"date": "2024-01-01", "league": "de.bl1", "season": "2023-2024", "home_team": "One",
            "away_team": "Two", "home_score": 1, "away_score": 0}
    monkeypatch.setattr(v6_production.v6_cc0, "read_objects",
                        lambda store, pin, project, executor: [project(base)])
    monkeypatch.setattr(v6_production, "_existing", lambda *args: ([], 0))
    monkeypatch.setenv("V6_DAILY_ARCHIVE_READ_ENABLED", "1")
    mixed, info = v6_production.load_archive()
    assert len(mixed) == 2 and info["daily_verified_rows"] == 1 and info["cc0_rows"] == 1
    conflict = dict(mixed[0], home_score=5)
    retained, _, conflicts = v6_production.merge([mixed[0], conflict], protected_count=1)
    assert retained == [mixed[0]] and conflicts == 1
    with engine.begin() as db:
        upsert_observations(db, [fixture("bzzoiro", kickoff, full=[2, 0])], now=now)
    with engine.connect() as db:
        assert worker.archive_matches(db, s3, now)["quarantine_markers"] == 1
        assert worker.archive_matches(db, s3, now)["quarantine_markers"] == 0
    assert len(s3.list_objects(archive.PREFIX)) == 3
    retained, info = v6_production.load_archive()
    assert len(retained) == 1 and info["daily_errors"] == {"quarantined": 1}


def test_source_outage_retry_budget_license_and_empty(monkeypatch):
    monkeypatch.setattr("app.providers.v6_daily.sleep", lambda _: None)
    requests = []

    def response(req):
        requests.append(req)
        if len(requests) == 1:
            raise httpx.ConnectError("network", request=req)
        if len(requests) == 2:
            return httpx.Response(200, headers={"RateLimit": '"football";r=0;t=3600'},
                                  json={"results": [], "next": None})
        raise AssertionError("provider quota should prevent additional requests")

    day = date(2026, 12, 12)
    with httpx.Client(transport=httpx.MockTransport(response)) as client:
        disabled = Sources(client)
        with pytest.raises(Exception, match="LICENSE_BLOCKED"):
            disabled.bzz_fixtures(5, day, day)
        assert requests == []
        allowed = Sources(client, bzz_allowed=True, token="unit-test")
        assert allowed.bzz_fixtures(5, day, day) == []
        with pytest.raises(Exception, match="RATE_LIMITED"):
            allowed.bzz_fixtures(5, day, day)
        assert len(requests) == 2
        assert allowed.quota()["bzzoiro_remaining"] == 0
        assert requests[0].url.host == httpx.URL(BZZ).host


def test_sql_lock_and_read_only_api(engine, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api.v6_daily import session
    from app.main import app

    now = datetime.now(timezone.utc)
    kickoff = now + timedelta(minutes=30)
    def work(db, stamp):
        with db.begin():
            upsert_observations(db, [fixture("bzzoiro", kickoff)], now=stamp)
        return {"written": 1}

    with engine.connect() as db, db.begin():
        db.execute(text("select pg_advisory_xact_lock(:lock)"), {"lock": worker.LOCK})
        assert worker.run(engine, "fixtures", work)["status"] == "LOCK_BUSY"
    assert worker.run(engine, "fixtures", work)["status"] == "SUCCESS"
    with engine.begin() as db:
        assert db.scalar(select(runs.c.report)) == {"written": 1}

    monkeypatch.setattr(session, "SessionLocal", sessionmaker(bind=engine))
    client = TestClient(app)
    assert client.get("/api/v1/v6/daily/operations").status_code == 404
    monkeypatch.setenv("V6_DAILY_READ_ENABLED", "1")
    response = client.get("/api/v1/v6/daily/operations")
    assert response.status_code == 200
    assert response.json()["active_postgres_matches"] == 1
    day = kickoff.astimezone(ISTANBUL).date()
    response = client.get("/api/v1/v6/daily/matches", params={"day": day.isoformat()})
    assert response.json()["matches"][0]["score"] is None
    assert client.get("/api/v1/v6/daily/predictions").json()["predictions"] == []
    assert client.get("/api/v1/v6/daily/performance", params={"days": 30}).json()["models"] == []
    assert client.get("/api/v1/v6/daily/performance", params={"days": 10}).status_code == 422


def test_fixture_batch_and_final_job_are_independent(engine, monkeypatch):
    from app.api.v6_daily import public_match

    now = datetime.now(timezone.utc)
    kickoff = now - timedelta(hours=3)
    records = [fixture(source, kickoff, full=[1, 0]) for source in ("bzzoiro", "openligadb")]
    source = SimpleNamespace(collect=lambda first, last: records, report=[{"status": "AVAILABLE"}], quota=lambda: {})
    with engine.connect() as db:
        report = worker.collect(db, source, "fixtures", now)
        assert report["collected"] == 2 and report["batch_id"] is not None
        with db.begin():
            assert db.scalar(select(matches.c.id)) is None
            assert db.scalar(select(fixture_batches.c.applied_at)) is None
        assert worker.apply_fixture_batches(db, now)["batches_applied"] == 1
        assert worker.apply_fixture_batches(db, now)["batches_applied"] == 0
        with db.begin():
            row = query_match(db)
            assert row["final"] is None
            assert public_match(row)["fixture_publication"] == "AVAILABLE"
            assert public_match(row)["final_status"] == "PENDING_VERIFICATION"
            assert upsert_observations(
                db, [fixture("bzzoiro", kickoff, full=[5, 1], source_id=15, league="it.1")],
                now=now, allow_create=False,
            ) == {"FIXTURE_NOT_REGISTERED": 1}
            upsert_observations(db, records, now=now, allow_create=False)
            row = query_match(db)
            assert row["final"]["score"] == [1, 0]
            assert public_match(row)["score"] is None
            assert public_match(row)["final_status"] == "PUBLICATION_DISABLED"
            monkeypatch.setenv("V6_DAILY_FINAL_READ_ENABLED", "1")
            assert public_match(row)["score"] == [1, 0]
            assert public_match(row)["fixture_status"] == "PLAYED"


def test_pinned_cc0_full_time_needs_bzzoiro_and_never_interprets_placeholder(engine):
    kickoff = datetime(2026, 9, 20, 14, tzinfo=timezone.utc)
    now = kickoff + timedelta(hours=3)
    rows = [
        {"date": "2026-09-20", "team1": "Liverpool FC", "team2": "Brentford", "score": {"ft": [2, 0]}},
        {"date": "2026-09-20", "team1": "Another", "team2": "Fixture", "score": [0, 0]},
    ]
    raw = json.dumps({"matches": rows}).encode()
    pin = Pin("fixture", sha256(raw).hexdigest(), date(2026, 9, 20), date(2026, 9, 20))
    parsed = parse(pin, "it.1", raw, pin.first_final, pin.last_final)
    assert len(parsed) == 1 and "kickoff" not in parsed[0]
    with pytest.raises(ValueError, match="OPENFOOTBALL_HASH_MISMATCH"):
        parse(pin, "it.1", raw + b" ", pin.first_final, pin.last_final)
    with engine.begin() as db:
        assert verify_openfootball(db, parsed, now=now)["ALTERNATIVE_IDENTITY_UNMATCHED"] == 1
        upsert_observations(db, [fixture("bzzoiro", kickoff, full=[2, 0], league="it.1")], now=now)
        assert verify_openfootball(db, [*parsed, *parsed], now=now)["AMBIGUOUS_ALTERNATIVE_FINAL"] == 1
        assert verify_openfootball(db, parsed, now=now)["VERIFIED_FINAL"] == 1
        assert query_match(db)["final"]["evidence"][1]["precision"] == "CALENDAR_DATE"
        assert verify_openfootball(db, parsed, now=now)["EXISTS"] == 1
        assert verify_openfootball(db, [{**parsed[0], "score": [0, 0]}], now=now)["SCORE_CONFLICT"] == 1
        assert query_match(db)["final"]["score"] == [2, 0]
