from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from threading import Barrier
from time import sleep

import pytest

from app.analysis import archive_readback as archive, daily_prediction as model, daily_preview
from app.analysis.r2_match_analysis import cutoff_at
from app.api import daily_prediction as api
from app.api.european_league_r2 import read_season
from app.jobs.daily_analysis_worker import ArchiveReads
from app.jobs.european_league_r2 import source_for
from app.storage.r2 import InMemoryObjectStore
from test_bulletin_predictions import DAY, KICKOFF, NOW, SEASON, fetch, setup, snapshot
from test_daily_analysis_worker import put_day
from test_real_daily_fixtures import sample_fixture


class ReceiptStore(InMemoryObjectStore):
    def get_object_with_info(self, key, limit):
        return self.get_object_bounded(key, limit), self.head_object(key)


def add_day(store, day, season):
    pin = source_for("fr.1", season)
    rows, manifest = put_day(store, pin, day, [("Paris", "Lille", [2, 1])])
    for key in (manifest, *(item.key for item in store.list_objects() if f"/date={day}/" in item.key)):
        store._last_modified[key] = cutoff_at(day + timedelta(days=2))
    return rows[0]


def test_full_ligue_1_history_deduplicates_and_retains_observation_across_three_seasons():
    store = ReceiptStore()
    days = (
        (date(2024, 12, 1), "2024-2025"),
        (date(2025, 12, 1), "2025-2026"),
        (date(2026, 11, 20), SEASON),
    )
    rows = [add_day(store, day, season) for day, season in days]
    add_day(store, DAY + timedelta(days=2), SEASON)
    reads = ArchiveReads(store, limit=30)
    index = archive.read_prediction_history(reads, "fr.1", SEASON, DAY, full=True, cached=False)
    assert index.complete
    assert reads.calls == {"list": 3, "get": 6}
    assert {row["id"] for row in index.rows} == {row["id"] for row in rows}
    assert all(row["observed_at"] == cutoff_at(date.fromisoformat(row["date"]) + timedelta(days=2))
               for row in index.rows)

    game = index.rows[-1]
    duplicate = {**game, "id": "alternate", "observed_at": game["observed_at"] + timedelta(days=1)}
    assert archive.merge_scored_history([duplicate, game]) == [game]
    assert model.known_before(index.rows, {"date": DAY.isoformat(), "id": "target"}, cutoff_at(DAY),
                              require_evidence=True) == index.rows
    with pytest.raises(ValueError, match="HISTORY_SCORE_CONFLICT"):
        archive.merge_scored_history([game, {**duplicate, "regulation": [1, 0]}])


def test_combined_get_still_verifies_parquet_sha_and_freshness():
    store = ReceiptStore()
    add_day(store, date(2026, 11, 23), SEASON)
    pin = source_for("fr.1", SEASON)
    keys = store.list_objects()
    manifest, = (item for item in keys if "/manifests/" in item.key)
    artifact, = (item for item in keys if item.key.endswith(".parquet"))
    altered = store.get_object(artifact.key) + b"0"
    store.put_object(artifact.key, altered, content_type="application/octet-stream")
    with pytest.raises(ValueError, match="PARQUET_SHA_MISMATCH"):
        read_season(ArchiveReads(store, limit=5), pin, manifest_items=[manifest])
    store.put_object(manifest.key, store.get_object(manifest.key), content_type="application/json",
                     metadata=manifest.metadata)
    with pytest.raises(ValueError, match="ARCHIVE_LIST_RECEIPT_CHANGED"):
        read_season(ArchiveReads(store, limit=5), pin, manifest_items=[manifest])


def test_manifest_index_is_reused_and_refreshed_by_generation(monkeypatch):
    store = ReceiptStore()
    tick = [9871]
    monkeypatch.setattr(archive, "archive_epoch", lambda: tick[0])
    add_day(store, date(2026, 11, 20), SEASON)
    first = ArchiveReads(store, limit=30)
    assert len(archive.read_prediction_history(first, "fr.1", SEASON, DAY).rows) == 1
    add_day(store, date(2026, 11, 21), SEASON)
    hit = ArchiveReads(store, limit=30)
    assert len(archive.read_prediction_history(hit, "fr.1", SEASON, DAY).rows) == 1
    assert hit.calls.total() == 0
    tick[0] += 1
    reopened = ArchiveReads(store, limit=30)
    assert len(archive.read_prediction_history(reopened, "fr.1", SEASON, DAY).rows) == 2
    assert reopened.calls == {"list": 3, "get": 4}


def test_bounded_index_does_not_promote_truncated_history_to_calibration(monkeypatch):
    from test_real_daily_fixtures import make_history
    monkeypatch.setattr(daily_preview, "history_for_fixture_day",
                        lambda *_args, **_kwargs: (archive.HistoryIndex(make_history(), [], False), 0))

    def attempt_to_calibrate(_):
        pytest.fail("A truncated archive must not be calibrated")

    monkeypatch.setattr(model, "calibrate", attempt_to_calibrate)
    report = daily_preview.prepare_previews(
        ReceiptStore(), {"day": DAY.isoformat(), "season": SEASON, "matches": [sample_fixture(KICKOFF)]},
        NOW, cached=False)
    result, = report["records"]
    assert result["forecast"]["status"] == "MODEL_NOT_CALIBRATED"
    assert not result["forecast"]["probabilities"]
    assert not result["history_coverage"]["complete"]


@pytest.mark.parametrize("stamp", [None, "unknown", "2026-12-01T15:00:00"])
def test_fixture_observation_missing_or_invalid_blocks_markets(stamp):
    from test_real_daily_fixtures import make_history
    report = daily_preview.statistical_preview(
        {**sample_fixture(KICKOFF), "source_observed_at": stamp}, make_history(),
        {"markets": {"BTTS": {"passed": True}}}, NOW)
    assert report["forecast"]["status"] == "KICKOFF_UNVERIFIED"
    assert not report["forecast"]["probabilities"]


def test_ten_concurrent_clients_share_one_verified_read(setup, monkeypatch):
    client, store, report = setup
    snapshot(store, report["matches"][0])
    store.get_object_with_info = lambda key, cap: (store.get_object_bounded(key, cap), store.head_object(key))
    open_calls = []

    def delayed():
        open_calls.append(True)
        sleep(.1)
        return store

    monkeypatch.setattr(api, "open_read_store", delayed)
    monkeypatch.setattr(api, "archive_epoch", lambda: 1)
    barrier = Barrier(10)

    def request(_):
        barrier.wait(timeout=5)
        return fetch(client)["metrics"]

    with ThreadPoolExecutor(max_workers=10) as pool:
        metrics = list(pool.map(request, range(10)))
    assert open_calls == [True]
    cold, = [item for item in metrics if item["cache"] == "MISS"]
    assert cold["r2_operations"] == {"list": 1, "get": 1, "head": 0}
    assert sum(item["r2_requests"] for item in metrics) == 2
    assert sum(item["sql_ledger_lookups"] for item in metrics) == 1


def test_score_dates_prioritize_reads_without_using_catalog_scores(monkeypatch):
    store = ReceiptStore()
    newest = date(2026, 11, 23)
    scored = date(2026, 11, 20)
    pin = source_for("fr.1", SEASON)
    put_day(store, pin, newest, [("Paris", "Lille", None)])
    add_day(store, scored, SEASON)
    monkeypatch.setattr(archive, "ONLINE_PARTITIONS", (1, 1, 1))
    reads = ArchiveReads(store, limit=20)
    catalog = lambda _: ({}, [{"date": scored.isoformat(), "regulation": [99, 99]}])
    index = archive.read_prediction_history(reads, "fr.1", SEASON, DAY, cached=False, catalog_loader=catalog)
    match, = index.rows
    assert match["date"] == scored.isoformat() and match["regulation"] == [2, 1]
    assert not index.complete
    assert reads.calls == {"list": 3, "get": 2}
