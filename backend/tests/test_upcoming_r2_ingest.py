"""Upcoming R2 ingestion safety contract — tests never reach network or real R2."""
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo
import pytest

from app.jobs import upcoming_r2_ingest as job

TODAY = datetime.now(ZoneInfo("Europe/Istanbul")).date()


def fixture_fetch(_source):
    return b"synthetic-source"


def setup(monkeypatch):
    monkeypatch.setattr(job, "read_source", lambda source, raw: (
        {"raw_sha256": "f" * 64},
        [{"date": (TODAY + timedelta(days=4)).isoformat(), "id": "f1",
          "home_team": "A", "away_team": "B", "regulation": None}]
        if source.league == "en.pl" else []))
    monkeypatch.setattr(job, "build_day", lambda source, sha, day, rows: (
        {"league": source.league, "season": job.SEASON, "date": day.isoformat(),
         "row_count": len(rows), "scores": 0, "sha256": "e" * 64},
        b"fixture"))
    return job.plan(TODAY, days=7, fetcher=fixture_fetch)


def test_plans_real_future_day_without_using_r2(monkeypatch):
    monkeypatch.setattr(job, "R2ObjectStore", lambda: (_ for _ in ()).throw(AssertionError("R2 opened")))
    dry = setup(monkeypatch)
    assert dry["status"] == "DRY_RUN_VALIDATED"
    assert dry["receipts"] == [
        {"league": "en.pl", "date": (TODAY + timedelta(days=4)).isoformat(),
         "rows": 1, "scores": 0, "sha256": "e" * 64}]
    assert dry["postgresql"] == "NOT_USED"
    assert dry["blocked"] == [{"league": "tr.1", "reason": "BLOCKED_SOURCE_LICENSE"}]


def test_bad_source_aborts_full_batch(monkeypatch):
    monkeypatch.setattr(job, "read_source", lambda *_: (_ for _ in ()).throw(ValueError("bad")))
    dry = job.plan(TODAY, days=7, fetcher=fixture_fetch)
    assert dry["status"] == "SOURCE_VERIFICATION_BLOCKED"
    with pytest.raises(ValueError, match="UNVERIFIED_BATCH"):
        job.execute(dry, approval=dry["approval_token"], store_factory=lambda: (_ for _ in ()).throw(AssertionError("R2 opened")))


def test_approval_and_bucket_fail_before_r2_open(monkeypatch):
    dry = setup(monkeypatch)
    with pytest.raises(ValueError, match="APPROVAL_MISMATCH"):
        job.execute(dry, approval="invalid", store_factory=lambda: (_ for _ in ()).throw(AssertionError("R2 opened")))
    monkeypatch.setattr(job, "get_settings", lambda: SimpleNamespace(r2_bucket="unapproved"))
    with pytest.raises(ValueError, match="R2_BUCKET_MISMATCH"):
        job.execute(dry, approval=dry["approval_token"], store_factory=lambda: (_ for _ in ()).throw(AssertionError("R2 opened")))


def test_rejects_unbounded_range_and_past():
    with pytest.raises(ValueError, match="INVALID_WINDOW"):
        job.plan(TODAY, days=15, fetcher=fixture_fetch)
    with pytest.raises(ValueError, match="OUTSIDE_UPCOMING_WINDOW"):
        job.plan(TODAY - timedelta(days=1), fetcher=fixture_fetch)
    with pytest.raises(ValueError, match="OUTSIDE_UPCOMING_WINDOW"):
        job.plan(TODAY + timedelta(days=2), days=14, fetcher=fixture_fetch)


def test_detects_existing_partition_conflict_before_write(monkeypatch):
    dry = setup(monkeypatch)
    monkeypatch.setattr(job, "get_settings", lambda: SimpleNamespace(r2_bucket=job.BUCKET))
    monkeypatch.setattr(job, "read_day", lambda *_: [{"id": "other", "date": dry["receipts"][0]["date"]}])
    monkeypatch.setattr("app.storage.r2.parquet_rows", lambda *_: [{"id": "f1"}])
    monkeypatch.setattr(job, "publish_day", lambda *_: (_ for _ in ()).throw(AssertionError("MUST NOT WRITE")))
    store = SimpleNamespace(bucket=job.BUCKET, client=SimpleNamespace(close=lambda: None))
    with pytest.raises(ValueError, match="EXISTING_DAY_CONFLICT"):
        job.execute(dry, approval=dry["approval_token"], store_factory=lambda: store)
