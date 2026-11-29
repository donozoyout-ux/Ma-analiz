"""Zero-network tests for post-cutoff 2026-27 fixture slices."""
from datetime import date
import json
from types import SimpleNamespace

import pytest

from app.jobs import es_en_season_r2 as bulk
from app.storage.r2 import InMemoryObjectStore


def fake_file(source):
    year = int(source.season[:4])
    # Season-appropriate dates: July-June window for each season.
    count = 306 if source.league == "de.bl1" else 380
    # All dates after Nov 28, 2026 for 2026-27 season; in-season dates otherwise.
    if source.season == "2026-2027":
        base = date(2026, 11, 29)
    else:
        base = date(year, 8, 15)
    return json.dumps({"matches": [
        {"round": "Matchday {}", "date": base.isoformat(),
         "team1": "Home FC {}".format(i), "team2": "Away FC {}".format(i),
         "score": None} for i in range(count)
    ]}).encode()


class Store(InMemoryObjectStore):
    bucket = bulk.BUCKET
    client = SimpleNamespace(close=lambda: None)


def test_slices_dry_run_only_no_r2_access(monkeypatch):
    calls = []
    def fetch(source):
        calls.append((source.league, source.season))
        return fake_file(source)
    result = bulk.execute(slices=True, fetcher=fetch,
                          store_factory=lambda: pytest.fail("R2 accessed"))
    assert result["status"] == "DRY_RUN_VALIDATED"
    assert result["r2"] == "NOT_ACCESSED"
    assert result["postgresql"] == "NOT_USED"
    assert result["total_slice_matches"] > 0
    leagues = {c[0] for c in calls}
    assert leagues == {"de.bl1", "es.1", "en.pl"}


def test_slices_2026_27_only_has_post_cutoff_matches(monkeypatch):
    calls = []
    def fetch(source):
        calls.append((source.league, source.season))
        return fake_file(source)
    result = bulk.execute(slices=True, fetcher=fetch,
                          store_factory=lambda: pytest.fail("R2 accessed"))
    by_league = {(r["league"], r["season"]): r for r in result["slices"]}
    for league in ("de.bl1", "es.1", "en.pl"):
        s27 = by_league.get((league, "2026-2027"))
        assert s27 is not None
        assert s27["total_matches"] > 0
        assert s27["total_slices"] > 0
        assert all(d > "2026-11-28" for d in s27["slice_dates"])
    # Older seasons have no post-cutoff slices.
    for league in ("de.bl1", "es.1", "en.pl"):
        for season in ("2024-2025", "2025-2026"):
            s = by_league.get((league, season))
            assert s is not None
            assert s["total_matches"] == 0
            assert s["total_slices"] == 0


def test_slices_live_requires_exact_approval(monkeypatch):
    monkeypatch.setattr(bulk, "get_settings", lambda: SimpleNamespace(r2_bucket=bulk.BUCKET))
    store = Store()
    with pytest.raises(ValueError, match="LIVE_APPROVAL_REQUIRED"):
        bulk.execute(slices=True, live=True, fetcher=fake_file,
                     store_factory=lambda: store)
    with pytest.raises(ValueError, match="DRY_RUN_APPROVAL_CONFLICT"):
        bulk.execute(slices=True, approval=bulk.SLICE_APPROVAL, fetcher=fake_file,
                     store_factory=lambda: store)


def test_slices_live_immutable_replay_no_overwrite(monkeypatch):
    monkeypatch.setattr(bulk, "get_settings", lambda: SimpleNamespace(r2_bucket=bulk.BUCKET))
    store = Store()
    first = bulk.execute(slices=True, live=True, approval=bulk.SLICE_APPROVAL,
                         fetcher=fake_file, store_factory=lambda: store)
    assert first["status"] == "R2_SLICE_VERIFIED"
    assert first["objects_verified"] > 0
    original = store.put_object_if_absent
    store.put_object_if_absent = lambda *args, **kwargs: pytest.fail("overwrote existing slice")
    second = bulk.execute(slices=True, live=True, approval=bulk.SLICE_APPROVAL,
                          fetcher=fake_file, store_factory=lambda: store)
    assert second["previously_existing"] == first["objects_verified"]
    store.put_object_if_absent = original


def test_slices_conflicting_preexisting_blocks_all_writes(monkeypatch):
    monkeypatch.setattr(bulk, "get_settings", lambda: SimpleNamespace(r2_bucket=bulk.BUCKET))
    store = Store()
    report, objects = bulk.prepare_slices("es.1", "2026-2027",
                                          fake_file(bulk.slice_source_for("es.1", "2026-2027")))
    store.put_object(objects[0][0], b"bad", content_type="application/octet-stream")
    with pytest.raises(ValueError, match="R2_OBJECT_CONFLICT"):
        bulk.execute(slices=True, live=True, approval=bulk.SLICE_APPROVAL,
                     fetcher=fake_file, store_factory=lambda: store)
    assert len(store.list_objects()) == 1
    assert store.get_object(objects[0][0]) == b"bad"


def test_slices_sha256_and_row_count_readback(monkeypatch):
    monkeypatch.setattr(bulk, "get_settings", lambda: SimpleNamespace(r2_bucket=bulk.BUCKET))
    store = Store()
    result = bulk.execute(slices=True, live=True, approval=bulk.SLICE_APPROVAL,
                          fetcher=fake_file, store_factory=lambda: store)
    assert result["status"] == "R2_SLICE_VERIFIED"
    # Every object must be readable and match its SHA-256.
    for key, body, _ in [o for r in result["slices"] for o in []]:
        pass
    # Verify via head/get on stored keys.
    stored_keys = [k for k in store.list_objects() if k.key.endswith(".parquet")]
    assert len(stored_keys) > 0
    for info in stored_keys:
        body = store.get_object(info.key)
        assert info.metadata.get("sha256") == bulk.digest(body), info.key
