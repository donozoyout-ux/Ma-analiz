from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.analysis import v105_odds_batch as batch

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
CLOCK = iter(range(1, 10_000))


def clock():
    return next(CLOCK)


def payload(**overrides):
    odds = {"home_win": 2.10, "draw": 3.30, "away_win": 3.10,
            "over_25_goals": 1.90, "under_25_goals": 1.90,
            "btts_yes": None, "btts_no": 1.85}
    odds.update(overrides)
    return {"event_id": 1, "odds": odds}


def test_map_bzzoiro_payload_maps_catalog_markets_and_nulls():
    quotes = batch.map_bzzoiro_payload(payload(), match_id="m1", captured_at=NOW)
    by_key = {(q.market_id, q.selection_id, str(q.line)): q for q in quotes}
    assert by_key[("MATCH_RESULT", "1", "None")].odds == Decimal("2.10")
    assert by_key[("TOTAL_GOALS", "OVER", "2.5")].odds == Decimal("1.90")
    assert by_key[("BTTS", "YES", "None")].odds is None  # null stays null
    assert all(q.provider == "bzzoiro" for q in quotes)
    # Markets the feed does not cover produce no rows at all.
    assert not any(q.market_id in ("TOTAL_CORNERS", "TOTAL_CARDS", "DOUBLE_CHANCE") for q in quotes)


def test_map_rejects_unlicensed_provider_and_bad_shape():
    with pytest.raises(ValueError, match="ODDS_PROVIDER_NOT_LICENSED"):
        batch.map_bzzoiro_payload(payload(), match_id="m1", captured_at=NOW, provider="scraper")
    with pytest.raises(ValueError, match="ODDS_SHAPE"):
        batch.map_bzzoiro_payload({"odds": []}, match_id="m1", captured_at=NOW)


def test_cache_hits_do_not_consume_quota():
    calls = []

    def fetcher(match_id):
        calls.append(match_id)
        return payload()

    collector = batch.LicensedOddsBatch(fetcher, daily_limit=2, clock=clock)
    first = collector.collect(["m1", "m2"], now=NOW)
    assert len(first) == 2 and collector.used == 2 and len(calls) == 2
    second = collector.collect(["m1", "m2"], now=NOW + timedelta(minutes=1))
    assert len(second) == 2 and collector.used == 2 and len(calls) == 2  # pure cache hits
    assert collector.collect(["m3"], now=NOW + timedelta(minutes=2)) == {}  # budget exhausted, fail closed
    assert collector.blocked is True


def test_daily_budget_rolls_over():
    calls = []

    def fetcher(match_id):
        calls.append(match_id)
        return payload()

    collector = batch.LicensedOddsBatch(fetcher, daily_limit=1, clock=clock)
    collector.collect(["m1"], now=NOW)
    assert collector.collect(["m2"], now=NOW) == {}
    collector.collect(["m3"], now=NOW + timedelta(days=1))  # new UTC day
    assert collector.used == 1 and len(calls) == 2


def test_ttl_expiry_refreshes():
    calls = []

    def fetcher(match_id):
        calls.append(match_id)
        return payload()

    collector = batch.LicensedOddsBatch(fetcher, daily_limit=10,
                                        ttl=timedelta(minutes=30), clock=clock)
    collector.collect(["m1"], now=NOW)
    # Advance the monotonic clock past the TTL (1800 seconds).
    for _ in range(1801):
        clock()
    collector.collect(["m1"], now=NOW + timedelta(hours=1))
    assert len(calls) == 2


def test_transport_failure_blocks_batch_and_invalid_payload_degrades_to_null():
    def broken(match_id):
        raise RuntimeError("network down")

    collector = batch.LicensedOddsBatch(broken, clock=clock)
    assert collector.collect(["m1", "m2"], now=NOW) == {}
    assert collector.blocked is True

    def invalid(match_id):
        return {"odds": {"home_win": "not-a-number"}}

    collector2 = batch.LicensedOddsBatch(invalid, clock=clock)
    out = collector2.collect(["m1"], now=NOW)
    assert out["m1"] == []  # invalid values degrade to no quotes, never crash


def test_batch_input_validation():
    collector = batch.LicensedOddsBatch(lambda m: payload(), clock=clock)
    with pytest.raises(ValueError, match="MATCH_IDS_REQUIRED"):
        collector.collect([], now=NOW)
    with pytest.raises(ValueError, match="BATCH_SIZE_LIMIT"):
        collector.collect([f"m{i}" for i in range(51)], now=NOW)
    with pytest.raises(ValueError, match="MATCH_ID_INVALID"):
        collector.collect([""], now=NOW)
    with pytest.raises(ValueError, match="NOW_TIMEZONE_REQUIRED"):
        collector.collect(["m1"], now=datetime(2026, 12, 19))
    with pytest.raises(ValueError, match="ODDS_PROVIDER_NOT_LICENSED"):
        batch.LicensedOddsBatch(lambda m: payload(), provider="goaloo")
    with pytest.raises(ValueError, match="FETCHER_REQUIRED"):
        batch.LicensedOddsBatch(None)
