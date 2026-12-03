from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from app.api import daily_prediction as api
from app.jobs.daily_analysis_snapshot import (
    canonical, lookup_daily_snapshot, read_daily_snapshot, read_snapshot, save_snapshot,
)
from app.jobs.daily_analysis_worker import publish_reviewed_day, run
from app.jobs.european_league_r2 import BUCKET, SOURCE_REVISIONS, build_day, digest, source_for
from app.jobs.es_en_season_r2 import parse_season
from app.main import app
from app.storage.r2 import InMemoryObjectStore, R2ObjectStore

DAY = date(2026, 11, 25)
LEAGUE = "de.bl1"
SEASON = "2026-2027"


def put_day(store, source, day, fixtures, *, source_sha="a" * 64):
    rows = parse_season(source, canonical({"matches": [
        {"team1": home, "team2": away, "round": f"Round {day} {index}",
         "date": day.isoformat(), "score": {"ft": score} if score is not None else {}}
        for index, (home, away, score) in enumerate(fixtures)
    ]}))
    manifest, payload = build_day(source, source_sha, day, rows)
    body = canonical(manifest)
    key = manifest["parquet_key"].split("/date=")[0] + f"/manifests/{day}/{digest(body)}.json"
    for path, data in ((manifest["parquet_key"], payload), (key, body)):
        store.put_object(path, data, content_type="application/octet-stream", metadata={"sha256": digest(data)})
        store._last_modified[path] = datetime.combine(day, datetime.min.time(), timezone.utc) + timedelta(hours=20)
    return rows, key


@pytest.fixture
def history():
    store = InMemoryObjectStore()
    pin = source_for(LEAGUE, SEASON)
    for offset in range(1, 21):
        # Newest 5 wins, next 5 draws, oldest 10 losses. Home/away samples alternate.
        a_score = [2, 0] if offset <= 5 else [1, 1] if offset <= 10 else [0, 3]
        rows = [("A", f"A-{offset}", a_score), (f"B-{offset}", "B", [0, 2])]
        if offset % 2 == 0:
            rows = [(away, home, score[::-1]) for home, away, score in rows]
        put_day(store, pin, DAY - timedelta(days=offset), rows)
    fixtures, manifest = put_day(store, pin, DAY, [("A", "B", None)])
    return store, fixtures[0], manifest


def test_worker_verified_form_receipts_and_retry(history):
    source, fixture, _ = history
    archive = InMemoryObjectStore()
    first = run(DAY, source, output=archive)
    second = run(DAY, source, output=archive)
    checks = [row for row in first["leagues"] if row["league"] == LEAGUE][0]
    receipt = checks["records"][0]
    assert first["status"] == "CHECKED" and first["snapshot_readbacks"] == 1
    assert next(row for row in first["leagues"] if row["league"] == "tr.1")["status"] == "BLOCKED_SOURCE_LICENSE"
    assert receipt["status"] == "ARCHIVED"
    assert next(row for row in second["leagues"] if row["league"] == LEAGUE)["records"][0]["status"] == "IDEMPOTENT_REUSED"
    assert len(archive.list_objects()) == 1
    entry, _ = read_daily_snapshot(archive, receipt["key"], receipt["sha256"])
    assert entry["match_id"] == fixture["id"] and entry["home_team_id"] == fixture["home_team_id"]
    assert entry["evidence"]["fixture"]["parquet_sha256"]
    assert len(entry["evidence"]["history"]) == 20
    profile = entry["analysis"]["report"]["teams"][0]
    assert [(profile["windows"][size]["wins"], profile["windows"][size]["draws"], profile["windows"][size]["losses"])
            for size in ("5", "10", "20")] == [(5, 0, 0), (5, 5, 0), (5, 5, 10)]
    assert profile["home"]["matches"] == profile["away"]["matches"] == 5
    assert set(profile["technical"]["metrics"].values()) == {None}

    if path := os.getenv("DAILY_ANALYSIS_FIXTURE_REPORT"):
        Path(path).write_text(json.dumps({"evidence": "SYNTHETIC_IN_MEMORY", "initial": first,
                                          "retry": second}, indent=2) + "\n", encoding="utf-8")


def test_snapshot_conflict_and_new_verified_source_revision(history, monkeypatch):
    source, _, _ = history
    archive = InMemoryObjectStore()
    run(DAY, source, output=archive)
    first = archive.list_objects()[0]
    entry = read_snapshot(archive, first.key, first.metadata["sha256"])
    conflicting = deepcopy(entry)
    conflicting["analysis"]["report"]["teams"][0]["coverage"]["used"] = 2
    with pytest.raises(RuntimeError, match="SNAPSHOT_CONFLICT"):
        save_snapshot(archive, conflicting, authorized=True)
    assert read_snapshot(archive, first.key, first.metadata["sha256"]) == entry

    monkeypatch.setitem(SOURCE_REVISIONS, "football.json", (*SOURCE_REVISIONS["football.json"], "1" * 40))
    replacement = InMemoryObjectStore()
    put_day(replacement, source_for(LEAGUE, SEASON), DAY, [("A", "B", None)], source_sha="b" * 64)
    assert run(DAY, replacement, output=archive)["snapshot_readbacks"] == 1
    assert len(archive.list_objects()) == 2
    report = lookup_daily_snapshot(archive, LEAGUE, SEASON, DAY, "A", "B", entry["match_id"])
    assert report["status"] == "INSUFFICIENT_DATA" and report["assessment"] is None


def test_bad_source_licence_or_parquet_and_budget_fail_closed(history):
    source, _, manifest_key = history
    manifest = json.loads(source.get_object(manifest_key))
    source.put_object(manifest["parquet_key"], b"broken", content_type="application/octet-stream")
    assert run(DAY, source)["status"] == "PARTIAL"
    assert run(DAY, source, max_reads=2)["source_calls"] == {"list": 2}

    forged = InMemoryObjectStore()
    pin = source_for(LEAGUE, SEASON)
    _, manifest_key = put_day(forged, pin, DAY, [("A", "B", None)])
    manifest = json.loads(forged.get_object(manifest_key))
    forged = InMemoryObjectStore()
    manifest["licence"] = "unknown"
    body = canonical(manifest)
    key = manifest_key.rsplit("/", 1)[0] + "/" + digest(body) + ".json"
    forged.put_object(key, body, content_type="application/json", metadata={"sha256": digest(body)})
    assert run(DAY, forged)["snapshot_readbacks"] == 0
    assert run(DAY, forged)["status"] == "PARTIAL"
    with pytest.raises(PermissionError, match="IN_MEMORY"):
        run(DAY, source, output=object())


def test_reviewed_publication_requires_external_gate_and_exact_fresh_plan(history, monkeypatch):
    source, _, _ = history
    destination = InMemoryObjectStore()

    class TestR2(R2ObjectStore):
        bucket = BUCKET

        def __init__(self, memory):
            self.memory = memory
            for name in ("list_objects_bounded", "get_object_bounded", "head_object", "put_object_if_absent"):
                setattr(self, name, getattr(memory, name))

    input_bucket = TestR2(source)
    output_bucket = TestR2(destination)
    monkeypatch.delenv("DAILY_ANALYSIS_PUBLISH_ENABLED", raising=False)
    monkeypatch.setenv("DAILY_ANALYSIS_APPROVED_PLAN_SHA256", "f" * 64)
    with pytest.raises(PermissionError, match="NOT_APPROVED"):
        publish_reviewed_day(DAY, input_bucket, output_bucket)
    monkeypatch.setenv("DAILY_ANALYSIS_PUBLISH_ENABLED", "true")
    with pytest.raises(PermissionError, match="PLAN_CHANGED"):
        publish_reviewed_day(DAY, input_bucket, output_bucket)
    assert not destination.list_objects()
    dry_run = run(DAY, input_bucket)
    monkeypatch.setenv("DAILY_ANALYSIS_APPROVED_PLAN_SHA256", dry_run["publication_plan_sha256"])
    assert publish_reviewed_day(DAY, input_bucket, output_bucket)[0]["status"] == "ARCHIVED"
    assert publish_reviewed_day(DAY, input_bucket, output_bucket)[0]["status"] == "IDEMPOTENT_REUSED"
    assert len(destination.list_objects()) == 1


def test_daily_api_snapshot_cache_and_safe_fallback(history, monkeypatch, caplog):
    source, target, _ = history
    archive = InMemoryObjectStore()
    run(DAY, source, output=archive)
    archive.bucket = BUCKET
    archive.client = SimpleNamespace(close=lambda: None)
    monkeypatch.setattr(api, "R2ObjectStore", lambda **kwargs: archive)
    monkeypatch.setattr(api, "get_settings", lambda: SimpleNamespace(app_env="production"))
    calls = []
    original = archive.list_objects_bounded

    def measured(*args):
        calls.append(args[0])
        return original(*args)

    monkeypatch.setattr(archive, "list_objects_bounded", measured)
    def fail_load(*args):
        pytest.fail("Ready snapshot must bypass season reads and computation")

    monkeypatch.setattr(api, "load", fail_load)
    caplog.set_level("INFO", logger="uvicorn.error")
    api._READY.clear()
    client = TestClient(app)
    path = "/api/v1/analysis/v3/daily-match"
    query = {"league": LEAGUE, "season": SEASON, "day": DAY.isoformat(),
             "home_team": "a", "away_team": "B", "match_id": target["id"]}
    try:
        for _ in range(2):
            response = client.get(path, params=query)
            assert response.status_code == 200
            assert response.json()["analysis_delivery"] == "SNAPSHOT"
            assert response.json()["source_evidence"]["fixture_revision"]
        assert len(calls) == 1
        assert "snapshot_cache=MISS season_cache=SKIPPED r2_reads=3 delivery=SNAPSHOT" in caplog.text
        assert "snapshot_cache=HIT season_cache=SKIPPED r2_reads=0 delivery=SNAPSHOT" in caplog.text

        api._READY.clear()
        key = archive.list_objects()[0].key
        archive.put_object(key, b"corrupt", content_type="application/json")
        monkeypatch.setattr(api, "load", lambda *_: [{**target, "observed_at": None}])
        response = client.get(path, params=query)
        assert response.status_code == 200
        assert response.json()["analysis_delivery"] == "COMPUTED"
        assert response.json()["assessment"] is None
        assert client.get(path, params={**query, "match_id": "unrelated"}).status_code == 404
    finally:
        api._READY.clear()
