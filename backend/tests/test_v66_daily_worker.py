"""V6.6 isolated daily worker tests. No PostgreSQL, no live R2 writes."""
from datetime import date, datetime, timedelta, timezone
import json
import os
import pathlib

import pytest

from app.jobs.v66_daily_worker import V66DailyWorker, day_iso, leagues_supported
from app.storage.r2_persistent_store import PersistentObjectStore
from app.storage.r2_prediction_ledger import capture, settle, entries, performance
from app.storage.r2_prediction_ledger import read as ledger_read


def make_store(tmp_path: str) -> PersistentObjectStore:
    root = os.path.join(tmp_path, "v66_test")
    return PersistentObjectStore(root=root)


def make_fixture(match_id: str, league: str = "de.bl1",
                 home: str = "Team A", away: str = "Team B",
                 day: str = "2026-12-12", score=None,
                 status: str = "SCHEDULED",
                 corners=None, first_half_corners=None,
                 yellow_cards=None, red_cards=None) -> dict:
    fx = {
        "id": match_id,
        "league_id": league,
        "home_team": home,
        "away_team": away,
        "date": day,
        "status": status,
        "score": score,
        "kickoff_time": "2026-12-12T18:00:00+00:00",
        "source_observed_at": "2026-12-12T09:00:00+00:00",
    }
    if corners is not None:
        fx["corners"] = corners
    if first_half_corners is not None:
        fx["first_half_corners"] = first_half_corners
    if yellow_cards is not None:
        fx["yellow_cards"] = yellow_cards
    if red_cards is not None:
        fx["red_cards"] = red_cards
    return fx


def make_forecast() -> dict:
    return {
        "model": "v66-test-model",
        "archive_sha256": "a" * 64,
        "bulletin_sha256": "b" * 64,
        "model_sha256": "c" * 64,
        "evidence_observed_at": "2026-12-12T09:00:00+00:00",
        "output": {
            "1X2": [0.5, 0.3, 0.2],
            "OVER_2_5": [0.6, 0.4],
            "BTTS": [0.5, 0.5],
            "CORNERS_OVER_9.5": [0.5, 0.5],
            "YELLOW_CARDS_OVER_3.5": [0.5, 0.5],
            "RED_CARDS_OVER_0.5": [0.5, 0.5],
        },
    }


NOW = datetime(2026, 12, 12, 9, tzinfo=timezone.utc)


def test_worker_run_day_collects_and_captures(monkeypatch, tmp_path):
    """Worker toplayıcı: fixtures toplanır, skor yoksa prediction capture edilir."""
    store = make_store(tmp_path)
    worker = V66DailyWorker(store, forecast_loader=lambda *_: make_forecast(), outcome_loader=lambda *_: None)

    import app.jobs.v66_daily_worker as dw
    monkeypatch.setattr(dw, "nearby_fixtures",
                        lambda day, now: {
                            "season": "2026-2027",
                            "matches": [make_fixture("m1"), make_fixture("m2")],
                            "failures": [], "blocked_leagues": [],
                        })

    result = worker.run_day(date(2026, 12, 12), now=NOW)

    assert result["status"] == "COMPLETED"
    assert result["postgres_connections"] == 0
    assert result["r2_writes"] == 0
    assert result["r2_deletes"] == 0
    assert result["restart_safe"] is True

    fix_step = [s for s in result["steps"] if s["step"] == "fixture_collection"][0]
    assert fix_step["count"] == 2

    pred_step = [s for s in result["steps"] if s["step"] == "prediction_capture"][0]
    assert pred_step["count"] == 2

    settle_step = [s for s in result["steps"] if s["step"] == "outcome_settlement"][0]
    assert settle_step["count"] == 0  # no scores -> nothing to settle

    tech_step = [s for s in result["steps"] if s["step"] == "technical_statistics"][0]
    assert tech_step["count"] == 0


def test_worker_idempotency_no_duplicate_writes(monkeypatch, tmp_path):
    """Aynı gün iki kez çalıştırıldığında prediction çatlamaz."""
    store = make_store(tmp_path)
    worker = V66DailyWorker(store, forecast_loader=lambda *_: make_forecast(),
                            outcome_loader=lambda *_: None)

    import app.jobs.v66_daily_worker as dw
    monkeypatch.setattr(dw, "nearby_fixtures",
                        lambda day, now: {
                            "season": "2026-2027",
                            "matches": [make_fixture("m1")],
                            "failures": [], "blocked_leagues": [],
                        })

    result1 = worker.run_day(date(2026, 12, 12), now=NOW)
    result2 = worker.run_day(date(2026, 12, 12), now=NOW)

    pred_step_1 = [s for s in result1["steps"] if s["step"] == "prediction_capture"][0]
    pred_step_2 = [s for s in result2["steps"] if s["step"] == "prediction_capture"][0]
    assert pred_step_1["count"] == 1
    assert pred_step_2["count"] == 0  # all already exist (idempotent)


def test_worker_settles_scored_match(monkeypatch, tmp_path):
    """Skorlu maç için prediction capture edilip settle edilir."""
    store = make_store(tmp_path)
    worker = V66DailyWorker(store)

    # First capture the prediction manually (capture rejects scored fixtures)
    fixture = make_fixture("m1", score=None, status="SCHEDULED")
    forecast = make_forecast()
    capture(store, fixture, forecast, now=NOW)

    # Then run worker with a scored fixture
    import app.jobs.v66_daily_worker as dw
    monkeypatch.setattr(dw, "nearby_fixtures",
                        lambda day, now: {
                            "season": "2026-2027",
                            "matches": [make_fixture("m1", score=[2, 1], status="FINISHED")],
                            "failures": [], "blocked_leagues": [],
                        })

    # Single source score and missing outcome adapter must not settle a prediction.
    result = worker.run_day(date(2026, 12, 12), now=NOW)

    assert result["status"] == "PARTIAL"
    settle_step = [s for s in result["steps"] if s["step"] == "outcome_settlement"][0]
    assert settle_step["count"] == 0
    assert settle_step["status"] == "BLOCKED_SOURCE_ADAPTER"
    assert not list(entries(store, "settlement"))


def test_persistent_store_restart_safe(tmp_path):
    store = make_store(tmp_path)
    fixture = make_fixture("restart-1")
    forecast = make_forecast()
    capture(store, fixture, forecast, now=NOW)

    # Re-open store (simulates restart)
    store2 = PersistentObjectStore(root=os.path.join(tmp_path, "v66_test"))
    entries_pred = list(entries(store2, "prediction"))
    assert len(entries_pred) == 1
    assert entries_pred[0]["payload"]["match_id"] == "restart-1"


def test_technical_stats_recorded(monkeypatch, tmp_path):
    store = make_store(tmp_path)
    worker = V66DailyWorker(store)
    fixtures = [make_fixture("tech-1", corners=[6, 4],
                             first_half_corners=[3, 2],
                             yellow_cards=[2, 1], red_cards=[0, 0])]

    import app.jobs.v66_daily_worker as dw
    monkeypatch.setattr(dw, "nearby_fixtures",
                        lambda day, now: {
                            "season": "2026-2027", "matches": fixtures,
                            "failures": [], "blocked_leagues": [],
                        })

    result = worker.run_day(date(2026, 12, 12), now=NOW)
    tech_step = [s for s in result["steps"] if s["step"] == "technical_statistics"][0]
    assert tech_step["count"] == 1


def test_missing_technical_data_keeps_pending(monkeypatch, tmp_path):
    store = make_store(tmp_path)
    worker = V66DailyWorker(store)
    fixtures = [make_fixture("pending-1", score=None, status="SCHEDULED")]

    import app.jobs.v66_daily_worker as dw
    monkeypatch.setattr(dw, "nearby_fixtures",
                        lambda day, now: {
                            "season": "2026-2027", "matches": fixtures,
                            "failures": [], "blocked_leagues": [],
                        })

    result = worker.run_day(date(2026, 12, 12), now=NOW)
    settle_step = [s for s in result["steps"] if s["step"] == "outcome_settlement"][0]
    assert settle_step["count"] == 0


def test_leagues_supported():
    leagues = leagues_supported()
    assert "domestic_leagues" in leagues
    assert "european_cups" in leagues
    assert "de.bl1" in leagues["domestic_leagues"]
    assert "en.pl" in leagues["domestic_leagues"]
    assert "es.1" in leagues["domestic_leagues"]


def test_day_iso_helper():
    m = {"date": "2026-12-12"}
    assert day_iso(m) == "2026-12-12"
    from zoneinfo import ZoneInfo
    expected = datetime.now(ZoneInfo("Europe/Istanbul")).date().isoformat()
    assert day_iso({}) == expected


def test_performance_returns_no_certified(tmp_path):
    store = make_store(tmp_path)
    result = performance(store, now=NOW, days=7)
    assert result["publishable"] is False
    assert result["promotion"] == "NO_GO"
    assert result["models"] == []


def test_corrupt_archive_detection(tmp_path):
    """Bozuk archive dosyası tespiti: geçersiz SHA-256."""
    store = make_store(tmp_path)
    fixture = make_fixture("corrupt-1")
    forecast = make_forecast()
    capture(store, fixture, forecast, now=NOW)

    # Tamper with stored object
    from app.storage.r2_prediction_ledger import key
    path = key("prediction", "corrupt-1")
    obj_path = store._path(path)
    obj_path.write_bytes(b"corrupted-data")
    meta_path = store._path(path + ".meta")
    meta_path.write_text(json.dumps({"sha256": "0" * 64}))

    # Readback should fail integrity check
    with pytest.raises(ValueError, match="LEDGER_OBJECT_HASH"):
        ledger_read(store, "prediction", "corrupt-1")


def test_worker_status_api_shape(tmp_path):
    store = make_store(tmp_path)
    worker = V66DailyWorker(store)
    check = worker.persistence_check()
    assert check["restart_safe"] is True
    assert check["store_type"] == "PersistentObjectStore"


def test_two_source_settlement_required(tmp_path):
    """İki kaynak doğrulaması olmadan settle başarısız olmalı."""
    store = make_store(tmp_path)
    fixture = make_fixture("twosrc-1", score=None, status="SCHEDULED")
    forecast = make_forecast()
    capture(store, fixture, forecast, now=NOW)

    outcome = {
        "match_id": "twosrc-1", "league": "de.bl1",
        "home_team": "Team A", "away_team": "Team B",
        "day": "2026-12-12",
        "observed_at": "2026-12-12T21:00:00+00:00",
        "status": "FINAL", "regulation_verified": True,
        "score": [2, 1],
        # Only one source receipt -> should fail
        "source_receipts": [
            {"source": "src-1", "sha256": "a" * 64, "score": [2, 1],
             "observed_at": "2026-12-12T21:00:00+00:00"},
        ],
    }
    with pytest.raises(ValueError, match="LEDGER_TWO_SOURCE_CLAIMS_REQUIRED"):
        settle(store, "twosrc-1", outcome, now=datetime(2026, 12, 12, 21, tzinfo=timezone.utc))


def test_default_worker_does_not_invent_forecasts(monkeypatch, tmp_path):
    import app.jobs.v66_daily_worker as dw
    monkeypatch.setattr(dw, "nearby_fixtures", lambda *_: {
        "matches": [make_fixture("m1")], "failures": [], "blocked_leagues": []})
    store = make_store(tmp_path)
    result = V66DailyWorker(store).run_day(date(2026, 12, 12), now=NOW)
    assert result["status"] == "PARTIAL"
    assert not list(entries(store, "prediction"))


def test_store_exclusive_and_path_scope(tmp_path):
    store = make_store(tmp_path)
    store.put_object_if_absent("test/x.json", b"first", content_type="application/json")
    with pytest.raises(FileExistsError):
        store.put_object_if_absent("test/x.json", b"second", content_type="application/json")
    assert store.get_object("test/x.json") == b"first"
    for key in ("../outside", "/absolute", "nested/../../escape"):
        with pytest.raises(ValueError, match="UNSAFE_OBJECT_KEY"):
            store.get_object(key)
