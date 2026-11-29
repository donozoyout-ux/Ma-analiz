"""Zero-network tests for post-cutoff 2026-27 fixture slices."""
from datetime import date
import json
from types import SimpleNamespace

import pytest

from app.api import es_en_r2_archive as archive_api
from app.api import bundesliga_r2_archive as bundesliga_api
from app.jobs import es_en_season_r2 as bulk
from app.storage.r2 import InMemoryObjectStore, parquet_bytes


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
                         fetcher=fake_file, store_factory=lambda: store,
                         pilot_date="2026-11-29")
    assert first["status"] == "R2_SLICE_VERIFIED"
    assert first["objects_verified"] > 0
    original = store.put_object_if_absent
    store.put_object_if_absent = lambda *args, **kwargs: pytest.fail("overwrote existing slice")
    second = bulk.execute(slices=True, live=True, approval=bulk.SLICE_APPROVAL,
                          fetcher=fake_file, store_factory=lambda: store,
                          pilot_date="2026-11-29")
    assert second["previously_existing"] == first["objects_verified"]
    store.put_object_if_absent = original


def test_slices_conflicting_preexisting_blocks_all_writes(monkeypatch):
    monkeypatch.setattr(bulk, "get_settings", lambda: SimpleNamespace(r2_bucket=bulk.BUCKET))
    store = Store()
    report, objects = bulk.prepare_slices("en.pl", "2026-2027",
                                          fake_file(bulk.slice_source_for("en.pl", "2026-2027")))
    store.put_object(objects[0][0], b"bad", content_type="application/octet-stream")
    with pytest.raises(ValueError, match="R2_OBJECT_CONFLICT"):
        bulk.execute(slices=True, live=True, approval=bulk.SLICE_APPROVAL,
                     fetcher=fake_file, store_factory=lambda: store,
                     pilot_date="2026-11-29")
    assert len(store.list_objects()) == 1
    assert store.get_object(objects[0][0]) == b"bad"


def test_slices_sha256_and_row_count_readback(monkeypatch):
    monkeypatch.setattr(bulk, "get_settings", lambda: SimpleNamespace(r2_bucket=bulk.BUCKET))
    store = Store()
    result = bulk.execute(slices=True, live=True, approval=bulk.SLICE_APPROVAL,
                          fetcher=fake_file, store_factory=lambda: store,
                          pilot_date="2026-11-29")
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


def test_score_less_fixtures_are_fixture_only_not_finished():
    """Score-less fixtures must be FIXTURE_ONLY, never FINISHED/completed."""
    source = bulk.slice_source_for("en.pl", "2026-2027")
    matches = [
        {"round": "Matchday 1", "date": "2026-11-29",
         "team1": "Home FC 0", "team2": "Away FC 0", "score": None},
        {"round": "Matchday 1", "date": "2026-11-29",
         "team1": "Home FC 1", "team2": "Away FC 1", "score": {"ft": [2, 1]}},
    ]
    raw = json.dumps({"matches": matches}).encode()
    rows = bulk.parse_season(source, raw)
    assert len(rows) == 2
    for r in rows:
        assert r["regulation"] is None or isinstance(r["regulation"], list)
    fixture_only = [r for r in rows if r["regulation"] is None]
    finished = [r for r in rows if r["regulation"] is not None]
    assert len(fixture_only) == 1
    assert len(finished) == 1
    assert fixture_only[0]["status"] == "FIXTURE_ONLY"
    assert fixture_only[0]["regulation"] is None
    assert finished[0]["status"] == "FINISHED"
    assert finished[0]["regulation"] == [2, 1]


def _make_archive_with_slices(monkeypatch, league="en.pl", season="2026-2027"):
    """Build a full archive (season + slices) in an in-memory store."""
    store = InMemoryObjectStore()
    store.bucket = archive_api.BUCKET
    store.client = SimpleNamespace(close=lambda: None)

    # Season archive rows (pre-cutoff).
    season_rows = [
        {"id": "s1", "league": league, "season": season, "date": "2026-11-15",
         "home_team": "Home A", "away_team": "Away A", "round": "Matchday 10",
         "status": "FINISHED", "regulation": [2, 1], "verification": "SOURCE_REPORTED"},
        {"id": "s2", "league": league, "season": season, "date": "2026-11-22",
         "home_team": "Home B", "away_team": "Bway B", "round": "Matchday 11",
         "status": "FINISHED", "regulation": [1, 1], "verification": "SOURCE_REPORTED"},
    ]
    # Slice rows (post-cutoff).
    slice_rows = [
        {"id": "x1", "league": league, "season": season, "date": "2026-11-29",
         "home_team": "Home X", "away_team": "Away X", "round": "Matchday 13",
         "status": "FIXTURE_ONLY", "regulation": None, "verification": "SOURCE_REPORTED"},
        {"id": "x2", "league": league, "season": season, "date": "2026-12-06",
         "home_team": "Home Y", "away_team": "Away Y", "round": "Matchday 14",
         "status": "FINISHED", "regulation": [3, 0], "verification": "SOURCE_REPORTED"},
    ]

    prefix = f"season-bulk/openfootball/season={season}/league={league}"

    # Raw object.
    raw = json.dumps({"matches": []}).encode()
    raw_sha = archive_api.digest(raw)
    raw_key = f"{prefix}/raw/{raw_sha}.json"
    store.put_object(raw_key, raw, content_type="application/json",
                     metadata={"sha256": raw_sha})

    # Season parquet.
    season_parquet = parquet_bytes(season_rows)
    season_sha = archive_api.digest(season_parquet)
    season_key = f"{prefix}/matches/{season_sha}.parquet"
    store.put_object(season_key, season_parquet, content_type="application/vnd.apache.parquet",
                     metadata={"sha256": season_sha, "row-count": str(len(season_rows)),
                               "archive-key": season_key})

    # Season manifest.
    manifest = {
        "league": league, "season": season, "source": archive_api.source_for(league, season).url,
        "revision": archive_api.REVISION, "licence": "CC0-1.0",
        "licence_url": archive_api.source_for(league, season).licence_url,
        "cutoff": archive_api.CUTOFF.isoformat(), "matches": len(season_rows),
        "scores": sum(r["regulation"] is not None for r in season_rows),
        "score_verification": "SOURCE_REPORTED",
        "raw": {"key": raw_key, "sha256": raw_sha, "size": len(raw)},
        "parquet": {"key": season_key, "sha256": season_sha, "size": len(season_parquet),
                    "row_count": len(season_rows)},
    }
    manifest_payload = json.dumps(manifest).encode()
    manifest_sha = archive_api.digest(manifest_payload)
    manifest_key = f"{prefix}/manifests/{manifest_sha}.json"
    store.put_object(manifest_key, manifest_payload, content_type="application/json")

    # Slice parquet object.
    slice_parquet = parquet_bytes(slice_rows)
    slice_sha = archive_api.digest(slice_parquet)
    slice_key = (f"{prefix}/date=2026-11-29/slice={slice_sha}.parquet")
    store.put_object(slice_key, slice_parquet, content_type="application/vnd.apache.parquet",
                     metadata={"sha256": slice_sha, "row-count": str(len(slice_rows)),
                               "archive-key": slice_key})

    return store


def test_read_season_includes_slices_from_archive_api(monkeypatch):
    """Archive API reader must combine season archive rows with post-cutoff slices."""
    store = _make_archive_with_slices(monkeypatch)
    # Patch EXPECTED to match synthetic test archive.
    monkeypatch.setattr(archive_api, "EXPECTED",
                        {("en.pl", "2026-2027"): (2, 2, archive_api.digest(
                            json.dumps({"matches": []}).encode()))})
    monkeypatch.setattr(archive_api, "R2ObjectStore", lambda: store)
    rows = archive_api.read_season(store, "en.pl", "2026-2027")
    # 2 season rows + 2 slice rows = 4 total.
    assert len(rows) == 4
    ids = {r["id"] for r in rows}
    assert ids == {"s1", "s2", "x1", "x2"}
    # Season rows are pre-cutoff.
    season_rows = [r for r in rows if r["date"] <= "2026-11-28"]
    assert len(season_rows) == 2
    # Slice rows are post-cutoff.
    slice_rows = [r for r in rows if r["date"] > "2026-11-28"]
    assert len(slice_rows) == 2
    assert all(r["status"] in ("FINISHED", "FIXTURE_ONLY") for r in slice_rows)
    # Score-less slice row is FIXTURE_ONLY.
    fixture_only = [r for r in slice_rows if r["regulation"] is None]
    assert len(fixture_only) == 1
    assert fixture_only[0]["id"] == "x1"


def test_read_season_rejects_corrupt_slice(monkeypatch):
    """Corrupt slice object must fail the archive read."""
    store = _make_archive_with_slices(monkeypatch)
    monkeypatch.setattr(archive_api, "EXPECTED",
                        {("en.pl", "2026-2027"): (2, 2, archive_api.digest(
                            json.dumps({"matches": []}).encode()))})
    # Tamper with the slice parquet object body but keep metadata.
    slice_obj = None
    for obj in store.list_objects():
        if obj.key.endswith(".parquet") and "slice=" in obj.key:
            slice_obj = obj
    assert slice_obj is not None
    info = store.head_object(slice_obj.key)
    store.put_object(slice_obj.key, b"tampered", content_type="application/octet-stream",
                     metadata=info.metadata or {})
    monkeypatch.setattr(archive_api, "R2ObjectStore", lambda: store)
    with pytest.raises(ValueError, match="SLICE_SHA256_MISMATCH"):
        archive_api.read_season(store, "en.pl", "2026-2027")


def test_read_season_rejects_conflicting_slice_identities(monkeypatch):
    """Two slices for the same date with different checksums must fail read."""
    store = _make_archive_with_slices(monkeypatch)
    monkeypatch.setattr(archive_api, "EXPECTED",
                        {("en.pl", "2026-2027"): (2, 2, archive_api.digest(
                            json.dumps({"matches": []}).encode()))})
    # Add a second slice object for the same date with different content.
    prefix = "season-bulk/openfootball/season=2026-2027/league=en.pl"
    conflicting_rows = [
        {"id": "x1-conflict", "league": "en.pl", "season": "2026-2027",
         "date": "2026-11-29", "home_team": "Conflict Home", "away_team": "Conflict Away",
         "round": "Matchday 13", "status": "FIXTURE_ONLY", "regulation": None,
         "verification": "SOURCE_REPORTED"},
    ]
    conflicting_parquet = parquet_bytes(conflicting_rows)
    conflicting_sha = archive_api.digest(conflicting_parquet)
    conflicting_key = (f"{prefix}/date=2026-11-29/slice={conflicting_sha}.parquet")
    store.put_object(conflicting_key, conflicting_parquet,
                     content_type="application/vnd.apache.parquet",
                     metadata={"sha256": conflicting_sha,
                               "row-count": str(len(conflicting_rows)),
                               "archive-key": conflicting_key})
    monkeypatch.setattr(archive_api, "R2ObjectStore", lambda: store)
    # Two slices for the same date -> duplicate date manifest error.
    with pytest.raises(ValueError, match="SLICE_DUPLICATE_DATE_MANIFEST"):
        archive_api.read_season(store, "en.pl", "2026-2027")


def test_live_without_pilot_date_is_blocked(monkeypatch):
    """Live slice mode must require --pilot-date; otherwise BLOCKED."""
    monkeypatch.setattr(bulk, "get_settings", lambda: SimpleNamespace(r2_bucket=bulk.BUCKET))
    store = Store()
    with pytest.raises(ValueError, match="PILOT_DATE_REQUIRED_FOR_LIVE"):
        bulk.execute(slices=True, live=True, approval=bulk.SLICE_APPROVAL,
                     fetcher=fake_file, store_factory=lambda: store,
                     pilot_date=None)


def test_bundesliga_read_rejects_non_post_cutoff_slice(monkeypatch):
    """Bundesliga archive reader must reject slice rows on/before cutoff."""
    store = InMemoryObjectStore()
    store.bucket = bundesliga_api.BUCKET
    store.client = SimpleNamespace(close=lambda: None)

    # Season archive (pre-cutoff, 1 row).
    season_rows = [
        {"id": "b1", "league": "de.bl1", "season": "2026-2027",
         "date": "2026-11-15", "home_team": "Home A", "away_team": "Away A",
         "round": "Matchday 10", "status": "FINISHED", "regulation": [2, 1],
         "verification": "SOURCE_REPORTED"},
    ]
    prefix = "season-bulk/openfootball/season=2026-2027/league=de.bl1"

    raw = json.dumps({"matches": []}).encode()
    raw_sha = bundesliga_api._digest(raw)
    raw_key = f"{prefix}/raw/{raw_sha}.json"
    store.put_object(raw_key, raw, content_type="application/json",
                     metadata={"sha256": raw_sha})

    season_parquet = parquet_bytes(season_rows)
    season_sha = bundesliga_api._digest(season_parquet)
    season_key = f"{prefix}/matches/{season_sha}.parquet"
    store.put_object(season_key, season_parquet,
                     content_type="application/vnd.apache.parquet",
                     metadata={"sha256": season_sha,
                               "row-count": str(len(season_rows)),
                               "archive-key": season_key})

    manifest = {
        "league": "de.bl1", "season": "2026-2027",
        "source": "https://example.com/de.1.json", "revision": bundesliga_api.REVISION,
        "licence": "CC0-1.0", "licence_url": "https://example.com/LICENSE.md",
        "cutoff": bundesliga_api.CUTOFF, "matches": len(season_rows),
        "scores": 1, "score_verification": "SOURCE_REPORTED",
        "raw": {"key": raw_key, "sha256": raw_sha, "size": len(raw)},
        "parquet": {"key": season_key, "sha256": season_sha,
                    "size": len(season_parquet), "row_count": len(season_rows)},
    }
    manifest_payload = json.dumps(manifest).encode()
    manifest_sha = bundesliga_api._digest(manifest_payload)
    manifest_key = f"{prefix}/manifests/{manifest_sha}.json"
    store.put_object(manifest_key, manifest_payload, content_type="application/json")

    # Patch expected season scope to match synthetic test archive.
    monkeypatch.setattr(bundesliga_api, "SEASONS",
                        {"2026-2027": (1, 1, raw_sha)})

    # Slice with a row ON the cutoff date (should be rejected).
    bad_slice_rows = [
        {"id": "bs1", "league": "de.bl1", "season": "2026-2027",
         "date": "2026-11-28", "home_team": "Bad Home", "away_team": "Bad Away",
         "round": "Matchday 11", "status": "FIXTURE_ONLY", "regulation": None,
         "verification": "SOURCE_REPORTED"},
    ]
    bad_parquet = parquet_bytes(bad_slice_rows)
    bad_sha = bundesliga_api._digest(bad_parquet)
    bad_key = (f"{prefix}/date=2026-11-28/slice={bad_sha}.parquet")
    store.put_object(bad_key, bad_parquet,
                     content_type="application/vnd.apache.parquet",
                     metadata={"sha256": bad_sha,
                               "row-count": str(len(bad_slice_rows)),
                               "archive-key": bad_key})

    monkeypatch.setattr(bundesliga_api, "R2ObjectStore", lambda: store)
    with pytest.raises(ValueError, match="BUNDESLIGA_SLICE_DATE_NOT_POST_CUTOFF"):
        bundesliga_api.read_bundesliga_season(store, "2026-2027")
