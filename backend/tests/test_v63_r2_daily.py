"""Offline V6.3 contract; no live SQL, R2 or provider requests."""
from datetime import date, datetime, timedelta, timezone

import pytest

from app.storage.r2 import InMemoryObjectStore
from app.storage.r2_daily import latest_snapshot, rehearse_snapshot

DAY = date(2026, 12, 12)
NOW = datetime(2026, 12, 12, 9, tzinfo=timezone.utc)


def bulletin():
    return {"day": DAY.isoformat(), "failures": [],
            "blocked_leagues": [{"league_id": "tr.1", "reason": "BLOCKED_SOURCE_LICENSE"}],
            "matches": [{"id": "offline-fixture", "date": DAY.isoformat(),
                         "league_id": "de.bl1", "league_name": "Bundesliga",
                         "season": "2026-2027", "home_team": "Offline A", "away_team": "Offline B",
                         "source": "OpenLigaDB", "source_match_id": "123",
                         "source_url": "https://example.invalid/fixture",
                         "source_observed_at": NOW.isoformat(),
                         "licence": "ODbL-1.0", "licence_url": "https://example.invalid/licence",
                         "kickoff_time": "2026-12-12T18:00:00+00:00",
                         "status": "SCHEDULED", "score": None}]}


def test_snapshot_idempotency_revision_and_corrupt_readback():
    store = InMemoryObjectStore()
    assert latest_snapshot(store, DAY, now=NOW) is None
    first = rehearse_snapshot(store, DAY, bulletin(), NOW)
    again = rehearse_snapshot(store, DAY, bulletin(), NOW)
    assert first["status"] == "CREATED" and again["status"] == "UNCHANGED"
    assert first["key"] == again["key"]
    assert len(store.list_objects()) == 1
    report = bulletin()
    report["matches"][0].update(status="SOURCE_SCORE_REPORTED", score=[0, 0])
    later = NOW + timedelta(hours=12)
    second = rehearse_snapshot(store, DAY, report, later)
    assert second["key"] != first["key"] and len(store.list_objects()) == 2
    found = latest_snapshot(store, DAY, now=later)
    assert found["matches"][0]["score"] == [0, 0]
    assert found["matches"][0]["status"] == "SOURCE_SCORE_REPORTED"
    store.put_object(second["key"], b"corrupt", content_type="application/json")
    with pytest.raises(ValueError, match="BULLETIN_HASH_MISMATCH"):
        latest_snapshot(store, DAY, now=later)


@pytest.mark.parametrize("problem,reason", [
    ("duplicate", "BULLETIN_DUPLICATE_ID"),
    ("blocked", "BULLETIN_SOURCE_OR_IDENTITY_BLOCKED"),
    ("future", "BULLETIN_FUTURE_EVIDENCE"),
    ("conflict", "BULLETIN_SOURCE_OR_IDENTITY_BLOCKED"),
    ("bad_score", "BULLETIN_SCORE_INVALID"),
])
def test_invalid_bulletins_never_write(problem, reason):
    store = InMemoryObjectStore()
    report = bulletin()
    row = report["matches"][0]
    if problem == "duplicate":
        report["matches"].append(dict(row))
    elif problem == "blocked":
        row["league_id"] = "tr.1"
    elif problem == "future":
        row["source_observed_at"] = (NOW + timedelta(seconds=1)).isoformat()
    elif problem == "conflict":
        row["schedule_conflict"] = True
    else:
        row["score"] = [False, 0]
    with pytest.raises(ValueError, match=reason):
        rehearse_snapshot(store, DAY, report, NOW)
    assert not store.list_objects()


def test_same_timestamp_conflict_and_no_live_writer():
    store = InMemoryObjectStore()
    rehearse_snapshot(store, DAY, bulletin(), NOW)
    revised = bulletin()
    revised["matches"][0]["status"] = "POSTPONED"
    rehearse_snapshot(store, DAY, revised, NOW)
    with pytest.raises(ValueError, match="BULLETIN_VERSION_CONFLICT"):
        latest_snapshot(store, DAY, now=NOW)
    with pytest.raises(PermissionError, match="ISOLATED_R2_ADAPTER_REQUIRED"):
        rehearse_snapshot(object(), DAY, bulletin(), NOW)


def test_daily_source_mode_never_opens_sql(monkeypatch):
    from app.api import daily_fixtures
    monkeypatch.setenv("MA_ANALIZ_STORAGE_MODE", "r2_only")
    def forbidden(*args, **kwargs):
        pytest.fail("SQL must not be opened in source-only mode")
    monkeypatch.setattr(daily_fixtures, "read_db", forbidden)
    report = bulletin()
    result = daily_fixtures.with_active_fixtures(report, DAY, NOW)
    assert result["matches"] == report["matches"]
    assert result["sql_coverage"]["status"] == "DISABLED_R2_ONLY"
    assert result["sql_coverage"]["active_matches"] is None
    assert result["fixture_storage_mode"] == "R2_SOURCE_ONLY"


def test_r2_only_snapshot_read_and_freshness(monkeypatch):
    from app.api import daily_prediction as api
    store = InMemoryObjectStore()
    report = bulletin()
    rehearse_snapshot(store, DAY, report, NOW)
    read = api.stored_fixtures(store, DAY, NOW)
    assert read["fixture_read_source"] == "R2_VERIFIED_SNAPSHOT"
    assert read["matches"][0]["id"] == "offline-fixture"
    assert read["verification"] == "SOURCE_REPORTED_NOT_INDEPENDENT_FINAL"
    assert api.stored_fixtures(store, DAY, NOW + timedelta(minutes=16)) is None
    monkeypatch.setattr(api, "source_block", lambda *_: "BLOCKED_SOURCE_LICENSE")
    with pytest.raises(ValueError, match="BULLETIN_SOURCE_SCOPE_BLOCKED"):
        api.stored_fixtures(store, DAY, NOW)


def test_sql_dependencies_disabled_in_r2_only(monkeypatch):
    from fastapi import HTTPException
    from app.api import daily_prediction, match_center
    from app.db import session
    monkeypatch.setenv("MA_ANALIZ_STORAGE_MODE", "r2_only")
    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected SQL connection")
    monkeypatch.setattr(daily_prediction, "read_db", forbidden)
    monkeypatch.setattr(match_center, "read_engine", forbidden)
    assert daily_prediction.publication_rows(DAY) == {}
    for dependency in (session.get_db, match_center.read_db):
        with pytest.raises(HTTPException) as error:
            next(dependency())
        assert error.value.status_code == 503
        assert error.value.detail == "POSTGRES_DISABLED_R2_ONLY"


def test_r2_only_web_mutation_blocked(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    monkeypatch.setenv("MA_ANALIZ_STORAGE_MODE", "r2_only")
    with TestClient(app) as client:
        assert client.get("/health/live").status_code == 200
        response = client.post("/api/v1/system/connections")
        assert response.status_code == 405
        assert response.json()["detail"] == "READ_ONLY_BETA"
