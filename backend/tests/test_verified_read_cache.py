"""Verified season read-cache contract: isolated and without DB/R2 credentials."""
import pytest

from app.analysis.verified_read_cache import VerifiedReadCache


def test_cache_reuses_successful_verified_snapshot_until_ttl():
    now = [100.0]
    cache = VerifiedReadCache(ttl_seconds=30, max_entries=2, clock=lambda: now[0])
    counts = [0]

    def verified():
        counts[0] += 1
        return [{"regulation": [1, 0]}]

    first = cache.get(("bucket", "en.pl", "2026-2027"), verified)
    first[0]["regulation"][0] = 999
    second = cache.get(("bucket", "en.pl", "2026-2027"), verified)
    assert second == [{"regulation": [1, 0]}]
    assert counts[0] == 1
    now[0] += 30
    assert cache.get(("bucket", "en.pl", "2026-2027"), verified) == second
    assert counts[0] == 2


def test_cache_never_stores_failed_source_verification():
    cache = VerifiedReadCache()
    attempts = [0]

    def load():
        attempts[0] += 1
        if attempts[0] == 1:
            raise IOError("VERIFIED_ARCHIVE_UNAVAILABLE")
        return [{"status": "VERIFIED"}]

    with pytest.raises(IOError, match="VERIFIED_ARCHIVE_UNAVAILABLE"):
        cache.get(("bucket", "de.bl1", "2026-2027"), load)
    assert cache.get(("bucket", "de.bl1", "2026-2027"), load) == [{"status": "VERIFIED"}]
    assert attempts[0] == 2


def test_cache_is_bounded_and_keyed_by_bucket_league_season():
    counter = [0]
    cache = VerifiedReadCache(max_entries=2)

    def load():
        counter[0] += 1
        return [{"id": counter[0]}]

    cache.get(("a", "de.bl1", "2026-2027"), load)
    cache.get(("b", "de.bl1", "2026-2027"), load)
    cache.get(("c", "de.bl1", "2026-2027"), load)
    cache.get(("a", "de.bl1", "2026-2027"), load)
    assert counter[0] == 4


def test_cache_validation_and_manual_invalidation():
    with pytest.raises(ValueError):
        VerifiedReadCache(ttl_seconds=61)
    c = VerifiedReadCache()
    c.get(("a", "b", "c"), lambda: [1])
    c.clear()
    assert c.get(("a", "b", "c"), lambda: [2]) == [2]



def test_concurrent_reads_share_one_verified_load():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event, Lock
    cache = VerifiedReadCache()
    entered, release = Event(), Event()
    lock = Lock()
    calls = []
    def load():
        with lock:
            calls.append(1)
        entered.set()
        assert release.wait(2)
        return [{"score": [1, 0]}]
    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks = [pool.submit(cache.get, ("b", "es.1", "s"), load) for _ in range(4)]
        assert entered.wait(2)
        release.set()
        rows = [task.result(timeout=3) for task in tasks]
    assert len(calls) == 1
    rows[0][0]["score"][0] = 99
    assert rows[1] == [{"score": [1, 0]}]


def test_follower_deadline_does_not_start_duplicate_load():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from time import monotonic
    cache = VerifiedReadCache()
    entered, release = Event(), Event()
    def load():
        entered.set()
        assert release.wait(2)
        return [1]
    with ThreadPoolExecutor(max_workers=1) as pool:
        leader = pool.submit(cache.get, ("b", "es.1", "s"), load)
        try:
            assert entered.wait(2)
            with pytest.raises(TimeoutError):
                cache.get(("b", "es.1", "s"), lambda: pytest.fail("duplicate load"),
                          deadline=monotonic() + 0.01)
        finally:
            release.set()
        assert leader.result(timeout=3) == [1]


def test_late_verified_result_is_not_cached():
    from time import monotonic
    cache = VerifiedReadCache()
    with pytest.raises(TimeoutError):
        cache.get(("b", "es.1", "s"), lambda: [1], deadline=monotonic()-1)
    assert cache.get(("b", "es.1", "s"), lambda: [2]) == [2]
