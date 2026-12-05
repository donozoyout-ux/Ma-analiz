from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.analysis import daily_prediction as model, daily_preview
from app.analysis.archive_readback import HistoryIndex
from app.analysis.r2_match_analysis import cutoff_at
from app.api import daily_prediction as api
from app.jobs.daily_analysis_snapshot import canonical
from app.jobs.daily_prediction_worker import prediction_key
from app.jobs.european_league_r2 import BUCKET, digest, source_for
from app.main import app
from app.storage.r2 import InMemoryObjectStore
from test_real_daily_fixtures import DAY, LEAGUE, NOW, SEASON, make_history, sample_fixture

URL = "/api/v1/predictions/bulletin"
KICKOFF = "2026-12-05T15:30:00Z"


@pytest.fixture
def setup(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW

    store = InMemoryObjectStore()
    store.bucket, store.client = BUCKET, SimpleNamespace(close=lambda: None)
    fixture = sample_fixture(KICKOFF)
    report = {"day": DAY.isoformat(), "season": SEASON, "matches": [fixture, fixture],
              "failures": [], "blocked_leagues": [{"league_id": "tr.1", "reason": "BLOCKED_SOURCE_LICENSE"}]}
    monkeypatch.setattr(api, "datetime", Clock)
    monkeypatch.setattr(api, "open_read_store", lambda: store)
    monkeypatch.setattr(api, "nearby_fixtures", lambda *args, **kwargs: report)
    monkeypatch.setattr(api, "publication_rows", lambda day: {})
    for cache in (api._BULLETIN, api._BULLETIN_PARTIAL, daily_preview._HISTORY):
        cache.clear()
    yield TestClient(app), store, report
    for cache in (api._BULLETIN, api._BULLETIN_PARTIAL, daily_preview._HISTORY):
        cache.clear()


def fetch(client):
    response = client.get(URL, params={"day": DAY.isoformat()})
    assert response.status_code == 200
    return response.json()


def snapshot(store, target, *, unverified_source=False, created=None, reverse=False):
    pin = source_for(LEAGUE, SEASON)
    made = created or NOW - timedelta(minutes=2)
    record = daily_preview.statistical_preview(target, make_history(), {"markets": {"BTTS": {"passed": True}}}, made)
    record["source"] = {"revision": "unapproved" if unverified_source else pin.revision, "source_url": pin.url,
                        "licence": pin.licence, "licence_url": pin.licence_url,
                        "observed_at": (cutoff_at(DAY) - timedelta(minutes=1)).isoformat()}
    record["evidence"] = [{"id": "goals", "text": "Son beş maçta gol ortalaması yükseldi."}]
    record["ai"] = {"model": "mock-groq", "status": "AVAILABLE", "sections": {"summary": [
        {"evidence_id": "unknown", "text": "Kanıtsız yorum"},
        {"evidence_id": "goals", "text": record["evidence"][0]["text"]},
    ]}}
    if reverse:
        record["home_team"], record["away_team"] = record["away_team"], record["home_team"]
    # The fixture source is simulated as observed before the forecast was created.
    record["forecast"]["status"] = "CALIBRATED"
    record["forecast"]["probabilities"] = {"BTTS": {"YES": .6, "NO": .4}}
    key = prediction_key(DAY, record["match_id"], model.VERSION, record["input_sha256"])
    body = canonical(record)
    store.put_object(key, body, content_type="application/json", metadata={"sha256": digest(body)})
    store._last_modified[key] = made + timedelta(seconds=1)


def test_snapshot_matches_one_verified_fixture_and_has_no_repeat_reads(setup, monkeypatch):
    client, store, report = setup
    snapshot(store, report["matches"][0])

    def unexpected(*args, **kwargs):
        pytest.fail("A verified snapshot must bypass history reads")

    monkeypatch.setattr(daily_preview, "history_for_fixture_day", unexpected)
    cold, warm = fetch(client), fetch(client)
    card, = cold["matches"]
    assert card["match_id"] == "stable"
    assert card["publication_status"] == "UNPUBLISHED" and card["analysis_status"] == "STATISTICAL_ONLY"
    assert card["markets"] == {"BTTS": {"selection": "YES", "probability": .6}}
    assert card["ai_summary"] == "Son beş maçta gol ortalaması yükseldi."
    assert card["evidence"]["ai_model"] == "mock-groq"
    assert warm["matches"] == cold["matches"]
    assert cold["metrics"]["snapshots_reused"] == 1
    assert cold["metrics"]["r2_requests"] == 3
    assert warm["metrics"]["cache"] == "HIT" and warm["metrics"]["r2_requests"] == 0


@pytest.mark.parametrize("mode, expected", [
    ("empty", "INSUFFICIENT_DATA"),
    ("uncalibrated", "MODEL_NOT_CALIBRATED"),
    ("date-only", "KICKOFF_UNVERIFIED"),
    ("timeout", "HISTORY_UNAVAILABLE"),
])
def test_absent_snapshot_uses_bounded_preview_without_unverified_percentages(setup, monkeypatch, mode, expected):
    client, _, report = setup
    if mode == "date-only":
        report["matches"] = [sample_fixture(None)]
    if mode == "timeout":
        def timed_out(*args, **kwargs):
            raise TimeoutError("read timed out")
        monkeypatch.setattr(daily_preview, "history_for_fixture_day", timed_out)
    else:
        monkeypatch.setattr(daily_preview, "history_for_fixture_day",
                            lambda *args, **kwargs: (HistoryIndex([] if mode == "empty" else make_history(), [], True), 0))
        monkeypatch.setattr(model, "calibrate",
                            lambda history: {"markets": {"BTTS": {"passed": mode == "date-only"}}})
    card, = fetch(client)["matches"]
    assert card["prediction_status"] == expected
    assert card["markets"] == card["probabilities"] == {}
    assert card["ai_summary"] is None
    if mode != "timeout":
        assert set(card["statistics"][0]["windows"]) == {"5", "10", "20"}


@pytest.mark.parametrize("case", ["source", "late", "wrong-pair"])
def test_rejects_unverified_snapshot_even_if_its_markets_are_calibrated(setup, monkeypatch, case):
    client, store, report = setup
    snapshot(store, report["matches"][0], unverified_source=case == "source", reverse=case == "wrong-pair",
             created=NOW + timedelta(hours=20) if case == "late" else None)
    monkeypatch.setattr(daily_preview, "history_for_fixture_day", lambda *args, **kwargs: (HistoryIndex([], [], True), 0))
    result = fetch(client)
    card, = result["matches"]
    assert result["metrics"]["snapshots_rejected"] == 1
    assert card["prediction_status"] == "INSUFFICIENT_DATA" and not card["markets"]


def test_missing_fixture_and_licence_block_skip_prediction_reads(setup):
    client, _, report = setup
    report["matches"] = [{**report["matches"][0], "league_id": "tr.1"}]
    result = fetch(client)
    assert result["matches"] == []
    assert result["blocked_leagues"] == report["blocked_leagues"]
    assert result["metrics"]["r2_requests"] == 0
    assert client.get(URL, params={"day": DAY - timedelta(days=4)}).status_code == 422


def test_unavailable_store_keeps_fixture_and_exposes_missing_data(setup, monkeypatch):
    client, _, report = setup
    report["failures"] = [{"league_id": "all", "reason": "R2_ARCHIVE_UNAVAILABLE"}]

    def offline():
        raise HTTPException(503, detail="R2_ARCHIVE_UNAVAILABLE")

    monkeypatch.setattr(api, "open_read_store", offline)
    result = fetch(client)
    card, = result["matches"]
    assert card["prediction_status"] == "HISTORY_UNAVAILABLE" and card["markets"] == {}
    assert result["failures"] == report["failures"]


def test_cached_preview_expires_at_kickoff(setup, monkeypatch):
    client, _, report = setup
    kickoff = NOW + timedelta(seconds=10)
    report["matches"] = [sample_fixture(kickoff.isoformat())]
    monkeypatch.setattr(daily_preview, "history_for_fixture_day", lambda *args, **kwargs: (HistoryIndex(make_history(), [], True), 0))
    monkeypatch.setattr(model, "calibrate", lambda history: {"markets": {"BTTS": {"passed": True}}})
    assert fetch(client)["matches"][0]["markets"]

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return kickoff

    before_clock = api.datetime
    monkeypatch.setattr(api, "archive_epoch", lambda: 1)
    fetch(client)
    monkeypatch.setattr(api, "datetime", Later)
    warmed = fetch(client)
    assert warmed["metrics"]["cache"] == "HIT"
    assert warmed["matches"][0]["prediction_status"] == "PREMATCH_WINDOW_CLOSED"
    assert warmed["matches"][0]["markets"] == {}
    monkeypatch.setattr(api, "datetime", before_clock)
    original = fetch(client)
    assert original["matches"][0]["markets"]
    assert original["matches"][0]["evidence"]["calibration"]
