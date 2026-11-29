"""Exercise the archive without network, SQL or live R2."""
from datetime import date
import json
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.api import european_league_r2 as api
from app.jobs import european_league_r2 as job
from app.storage.r2 import InMemoryObjectStore


DAY = date(2024, 8, 17)
SCOPE = ("fr.1", "2024-2025", DAY)


class Store(InMemoryObjectStore):
    bucket = job.BUCKET


@pytest.fixture
def source_bytes(monkeypatch):
    monkeypatch.setitem(job.SOURCE_COUNTS, "fr.1", (3, 3, 3))
    return job.canonical({"matches": [
        {"round": "1", "date": str(DAY), "team1": "A", "team2": "B", "score": {"ft": [0, 0]}},
        {"round": "1", "date": str(DAY), "team1": "C", "team2": "D"},
        {"round": "1", "date": "2024-08-18", "team1": "E", "team2": "F"},
    ]})


def pilot(source_bytes, store_factory, approval=None):
    return job.execute(scope=SCOPE, fetcher=lambda _: source_bytes,
                       store_factory=store_factory, approval=approval)


def test_single_day_requires_exact_approval_and_supports_idempotent_replay(monkeypatch, source_bytes):
    store = Store()
    monkeypatch.setattr(job, "get_settings", lambda: SimpleNamespace(r2_bucket=job.BUCKET))

    def forbidden():
        pytest.fail("Opened R2 without matching approval")

    report = pilot(source_bytes, forbidden)
    assert report["pilot"]["row_count"] == 2
    assert report["pilot"]["scores"] == 1
    assert report["pilot"]["raw_sha256"] == job.digest(source_bytes)
    with pytest.raises(ValueError, match="PILOT_APPROVAL_MISMATCH"):
        pilot(source_bytes, forbidden, report["approval_token"] + "x")
    with pytest.raises(ValueError, match="SINGLE_PILOT_SCOPE_REQUIRED"):
        job.execute(approval=report["approval_token"], store_factory=forbidden)
    first = pilot(source_bytes, lambda: store, report["approval_token"])
    manifest = first["pilot"]
    assert len(store.list_objects()) == 2
    assert job.digest(store.get_object(manifest["parquet_key"])) == manifest["sha256"]
    monkeypatch.setattr(store, "put_object_if_absent", lambda *a, **kw: pytest.fail("Rewrote object"))
    assert pilot(source_bytes, lambda: store, report["approval_token"]) == first


def test_older_revision_uploaded_last_cannot_replace_latest_score(monkeypatch, source_bytes):
    monkeypatch.setitem(job.SOURCE_REVISIONS, "football.json",
                        (job.REVISION, "1" * 40, "2" * 40))
    old_source, new_source, rescheduled_source = job.source_versions(*SCOPE[:2])
    store = Store()
    updated = json.loads(source_bytes)
    updated["matches"][1]["score"] = {"ft": [2, 1]}

    def publish(source, raw, day):
        report, rows = job.read_source(source, raw)
        manifest, payload = job.build_day(source, report["raw_sha256"], day, rows)
        job.publish_day(store, manifest, payload)
        return manifest, payload

    publish(new_source, job.canonical(updated), DAY)
    # This is the older revision's first upload, so its R2 timestamp is newer.
    old, old_payload = publish(old_source, source_bytes, DAY)
    assert len(store.list_objects()) == 4
    assert store.get_object(old["parquet_key"]) == old_payload
    visible = {row["home_team"]: row for row in api.read_season(store, rescheduled_source)}
    assert visible["C"]["regulation"] == [2, 1]

    updated["matches"][1]["date"] = "2024-08-18"
    publish(rescheduled_source, job.canonical(updated), date(2024, 8, 18))
    season = api.read_season(store, rescheduled_source)
    assert len(season) == 3
    assert [(row["date"], row["regulation"]) for row in season if row["home_team"] == "C"] == [
        ("2024-08-18", [2, 1]),
    ]

    store.put_object(old["parquet_key"], old_payload, content_type="application/octet-stream")
    with pytest.raises(ValueError, match="ARCHIVE_METADATA_MISMATCH"):
        api.read_season(store, rescheduled_source)


def test_conflicting_observations_for_same_revision_fail_closed(source_bytes):
    source = job.source_for(*SCOPE[:2])
    store = Store()
    for raw in (source_bytes, source_bytes.replace(b"[0,0]", b"[1,0]")):
        report, rows = job.read_source(source, raw)
        manifest, payload = job.build_day(source, report["raw_sha256"], DAY, rows)
        job.publish_day(store, manifest, payload)
    with pytest.raises(ValueError, match="SOURCE_REVISION_CONFLICT"):
        api.read_season(store, source)


def test_new_revision_cannot_silently_remove_observed_score(monkeypatch, source_bytes):
    monkeypatch.setitem(job.SOURCE_REVISIONS, "football.json", (job.REVISION, "1" * 40))
    old_source, new_source = job.source_versions(*SCOPE[:2])
    store = Store()
    for source, raw in ((old_source, source_bytes),
                        (new_source, source_bytes.replace(b'{"ft":[0,0]}', b'{}'))):
        report, rows = job.read_source(source, raw)
        manifest, payload = job.build_day(source, report["raw_sha256"], DAY, rows)
        job.publish_day(store, manifest, payload)
    with pytest.raises(ValueError, match="SOURCE_SCORE_REGRESSION"):
        api.read_season(store, new_source)


def test_uncommitted_payload_conflict_keeps_manifest_absent(source_bytes):
    store = Store()
    source = job.source_for(*SCOPE[:2])
    report, rows = job.read_source(source, source_bytes)
    manifest, payload = job.build_day(source, report["raw_sha256"], DAY, rows)
    store.put_object(manifest["parquet_key"], b"conflict", content_type="application/octet-stream")
    with pytest.raises(ValueError, match="R2_ARCHIVE_RECEIPT_MISMATCH"):
        job.publish_day(store, manifest, payload)
    assert api.read_season(store, source) == []
    assert store.get_object(manifest["parquet_key"]) == b"conflict"


def test_route_empty_filtered_and_rejects_corrupt_archive(monkeypatch, source_bytes):
    store = Store()
    monkeypatch.setattr(api, "R2ObjectStore", lambda: store)
    app = FastAPI()
    app.include_router(api.router)
    client = TestClient(app)
    route = "/archive/r2/european-leagues?league=fr.1&season=2024-2025"
    assert client.get(route).json()["published"] is False
    assert client.get(route.replace("fr.1", "unknown")).status_code == 422
    source = job.source_for(*SCOPE[:2])
    report, rows = job.read_source(source, source_bytes)
    manifest, payload = job.build_day(source, report["raw_sha256"], DAY, rows)
    job.publish_day(store, manifest, payload)
    response = client.get(route + "&team=a").json()
    assert response["published"] is True
    assert response["total"] == 1
    assert response["matches"][0]["regulation"] == [0, 0]
    key = store.list_objects(f"{job.prefix_for(source)}/manifests/")[0].key
    wrong_count = job.canonical({**manifest, "row_count": 3})
    store.put_object(key, wrong_count, content_type="application/json",
                     metadata={"sha256": job.digest(wrong_count)})
    with pytest.raises(ValueError, match="MANIFEST_SHA_MISMATCH"):
        api.read_season(store, source)
    store.delete_object(key)
    wrong_key = f"{job.prefix_for(source)}/manifests/{DAY}/{job.digest(wrong_count)}.json"
    store.put_object(wrong_key, wrong_count, content_type="application/json",
                     metadata={"sha256": job.digest(wrong_count)})
    with pytest.raises(ValueError, match="PARQUET_SCOPE_OR_ROW_COUNT_MISMATCH"):
        api.read_season(store, source)
    store.put_object(manifest["parquet_key"], payload[:-1], content_type="application/octet-stream")
    with pytest.raises(ValueError, match="PARQUET_SHA_MISMATCH"):
        api.read_season(store, source)
    assert client.get(route).status_code == 503


def test_belgian_tbc_games_do_not_inherit_previous_date():
    matches = job.text_matches(job.source_for("be.1", "2026-2027"), """= Jupiler Pro League 2026/27 (Belgium First Division A)
▪ 1. Round
  Fri Aug 7 2026
    20:45  Club Brugge v KV Kortrijk 3-0
  TBC (postponed)
    --:--  STVV v OH Leuven
▪ 2. Round (datum TBC)
  Lommel SK v KAA Gent
""".encode())
    assert [row["date"] for row in matches] == ["2026-08-07", None, None]
    assert [row["score"] for row in matches] == [{"ft": [3, 0]}, {}, {}]


def test_invalid_source_score_is_rejected(source_bytes):
    data = json.loads(source_bytes)
    data["matches"][0]["score"]["ft"] = [True, 0]
    with pytest.raises(ValueError, match="INVALID_SOURCE_SCORE"):
        job.read_source(job.source_for(*SCOPE[:2]), job.canonical(data))
