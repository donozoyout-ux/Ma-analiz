"""V6.4 daily collection tests; no SQL, external source or live R2 I/O."""
from datetime import timedelta

import pytest

from app.jobs import v64_daily_r2 as worker
from app.storage.r2 import InMemoryObjectStore
from test_v63_r2_daily import DAY, NOW, bulletin


class ReadOnlySource(InMemoryObjectStore):
    def put_object(self, *args, **kwargs):
        pytest.fail("Source write attempted")

    def put_object_if_absent(self, *args, **kwargs):
        pytest.fail("Source conditional write attempted")

    def delete_object(self, *args, **kwargs):
        pytest.fail("Source deletion attempted")


def test_review_isolated_roundtrip():
    source = ReadOnlySource()
    def collect(reads, day, started):
        assert day == DAY and started == NOW
        assert reads.limit == 180
        assert not hasattr(reads, "put_object")
        assert reads.list_objects("offline/") == []
        return bulletin()
    report, snapshot = worker.review(DAY, source, collector=collect, now=lambda: NOW)
    assert report["status"] == "REVIEW_READY"
    assert report["publication"] == "NO_GO"
    assert report["idempotent"] is True and report["isolated_objects"] == 1
    assert report["production_sql_write"] == report["production_r2_write"] == 0
    assert report["source_calls"] == {"list": 1}
    assert snapshot["matches"][0]["score"] is None
    assert not source.list_objects()


def test_partial_sources_do_not_create_snapshot():
    data = bulletin()
    data["failures"] = [{"league_id": "en.pl", "reason": "PINNED_SOURCE_UNAVAILABLE"}]
    report, snapshot = worker.review(DAY, ReadOnlySource(),
        collector=lambda *_: data, now=lambda: NOW)
    assert report["status"] == "PARTIAL"
    assert report["publication"] == "NO_GO"
    assert snapshot is None


def test_blocked_league_cannot_disappear_from_report():
    data = bulletin()
    data["blocked_leagues"] = []
    with pytest.raises(ValueError, match="DAILY_COLLECTION_SOURCE_SCOPE"):
        worker.review(DAY, ReadOnlySource(), collector=lambda *_: data, now=lambda: NOW)


def test_collection_window_rejected_before_source_read():
    def forbidden(*args):
        pytest.fail("Source read outside approved daily window")
    with pytest.raises(ValueError, match="DAILY_COLLECTION_DAY_OUTSIDE_WINDOW"):
        worker.review(DAY + timedelta(days=2), ReadOnlySource(),
                      collector=forbidden, now=lambda: NOW)


def test_regular_r2_credentials_are_not_a_fallback(monkeypatch):
    for name in ("R2_ENDPOINT", "R2_BUCKET", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"):
        monkeypatch.delenv("V64_READ_" + name, raising=False)
        monkeypatch.setenv(name, "offline-placeholder")
    with pytest.raises(PermissionError, match="V64_DEDICATED_READ_ONLY_R2_REQUIRED"):
        worker.readonly_store()
