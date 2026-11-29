"""Full backfill safety tests. Every write stays in a disposable in-memory store."""
from datetime import date

import pytest

from app.jobs import european_archive_batch as batch
from app.jobs import european_archive_full_backfill as full
from app.jobs import european_league_r2 as job
from app.storage.r2 import InMemoryObjectStore


class Store(InMemoryObjectStore):
    bucket = job.BUCKET


@pytest.fixture
def source(monkeypatch):
    monkeypatch.setattr(full, "LEAGUES", ("fr.1",))
    monkeypatch.setattr(full, "SEASONS", ("2024-2025",))
    monkeypatch.setitem(job.SOURCE_COUNTS, "fr.1", (4,))
    monkeypatch.setattr(batch, "PILOTS", {})
    return job.canonical({"matches": [
        {"round": str(i), "date": day, "team1": f"Home {i}", "team2": f"Away {i}",
         "score": {"ft": [i, 0]} if i else {}}
        for i, day in enumerate(("2024-08-01", "2024-08-02", "2024-08-09", "2024-08-10"))
    ]})


BINDING = {"GITHUB_SHA": "sha", "GITHUB_RUN_ID": "123"}
AS_OF = date(2024, 8, 11)


def test_scored_days_first_seven_calendar_day_limit_and_safe_replay(source):
    store = Store()
    plan, _ = full.prepare(store, binding=BINDING, as_of=AS_OF, fetcher=lambda _: source)
    assert store.list_objects() == []
    assert [(item["start"], item["end"], item["scores"]) for item in plan["batches"]] == [
        ("2024-08-02", "2024-08-02", 1), ("2024-08-09", "2024-08-10", 2),
        ("2024-08-01", "2024-08-01", 0),
    ]
    result = full.execute(store, plan, binding=BINDING, save=lambda _: None, fetcher=lambda _: source)
    assert result["status"] == "VERIFIED"
    scope = result["scopes"][0]
    assert (scope["uploaded"], scope["uploaded_scores"], scope["remaining"]) == (4, 3, 0)
    assert len(store.list_objects()) == 8
    store.put_object_if_absent = lambda *a, **kw: pytest.fail("Write on replay")
    replay = full.execute(store, plan, binding=BINDING, save=lambda _: None, fetcher=lambda _: source)
    assert replay["status"] == "VERIFIED" and replay["scopes"][0]["resume_skipped"] == 4


def test_source_change_and_failed_batch_stop_writes(monkeypatch, source):
    store = Store()
    plan, _ = full.prepare(store, binding=BINDING, as_of=AS_OF, fetcher=lambda _: source)
    changed = source.replace(b"[1,0]", b"[9,0]")
    with pytest.raises(ValueError, match="SOURCE_CHANGED_AFTER_APPROVAL"):
        full.execute(store, plan, binding=BINDING, save=lambda _: None, fetcher=lambda _: changed)
    assert store.list_objects() == []
    original = full.publish_day
    def fail_after_first(store, manifest, payload):
        if manifest["date"] != "2024-08-02":
            raise ValueError("simulated conflict")
        original(store, manifest, payload)
    monkeypatch.setattr(full, "publish_day", fail_after_first)
    result = full.execute(store, plan, binding=BINDING, save=lambda _: None, fetcher=lambda _: source)
    assert (result["status"], result["batches_verified"], result["failed_batches"]) == ("FAILED", 1, 1)
    assert result["scopes"][0]["uploaded"] == 1
    assert len(store.list_objects()) == 2


def test_reject_future_source_score_and_scope_binding(source):
    store = Store()
    with pytest.raises(ValueError, match="FUTURE_SOURCE_SCORE"):
        full.prepare(store, binding=BINDING, as_of=date(2024, 8, 9), fetcher=lambda _: source)
    plan, _ = full.prepare(store, binding=BINDING, as_of=AS_OF, fetcher=lambda _: source)
    with pytest.raises(ValueError, match="APPROVED_PLAN_BINDING_CHANGED"):
        full.execute(store, plan, binding={}, save=lambda _: None, fetcher=lambda _: source)
    assert store.list_objects() == []
