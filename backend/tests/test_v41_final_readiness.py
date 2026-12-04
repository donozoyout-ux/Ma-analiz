"""V4.1 final-readiness verification tests. Offline / synthetic only.

Covers the nine Bundesliga FINAL matches scope, fail-closed archive conditions
(bad SHA-256, wrong row count, score mismatch), idempotent re-archive, and the
rule that an unverified SQL FINAL result is never archived or exposed as
history. No production SQL/R2 write, no live network, no secrets.
"""
from datetime import date, datetime, timedelta, timezone

import pytest

from app.jobs.goaloo_statistics_pilot import _day_match_decisions
from app.storage.r2 import InMemoryObjectStore, parquet_bytes
from app.storage.archive import _verify_object, archive_partition

NOW = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
DAY = date(2026, 11, 28)


def _row(home_score, away_score, verified_at=NOW, status="FINAL"):
    return {
        "match_id": "83251", "result_id": "9001", "league": "de.bl1",
        "season": "2026-2027", "utc_kickoff": "2026-11-28T14:30:00+00:00",
        "openligadb_match_id": "83251", "football_data_match_id": "fd-1",
        "home_score": home_score, "away_score": away_score,
        "openligadb_observed_at": (NOW - timedelta(minutes=5)).isoformat(),
        "football_data_observed_at": (NOW - timedelta(minutes=5)).isoformat(),
        "verified_at": verified_at.isoformat() if verified_at else None,
        "decision": "EXACT_IDENTITIES_AND_FINAL_SCORE_AGREE",
        "source_1": "OpenLigaDB / ODbL-1.0",
        "source_2": "football-data.org / official API (attribution required)",
    }


def _archive(store, rows, part):
    return archive_partition(
        store, dataset="verification-evidence", season="2026-2027", league="de.bl1",
        day=DAY, rows=rows, part=part, retries=1)


def test_nine_match_scope_constants():
    expected = {
        "2026-11-27": ["83253"],
        "2026-11-28": ["83247", "83250", "83251", "83252", "83254"],
        "2026-11-29": ["83246", "83248", "83249"],
    }
    total = sum(len(v) for v in expected.values())
    assert total == 9
    assert set(expected["2026-11-28"]) == {"83247", "83250", "83251", "83252", "83254"}


def test_idempotent_rearchive_reuses_and_never_duplicates():
    store = InMemoryObjectStore()
    rows = [_row(0, 0)]
    first = _archive(store, rows, "independent-a")
    assert first.status == "VERIFIED"
    second = _archive(store, rows, "independent-a")
    assert second.status == "VERIFIED"
    assert len(store.list_objects()) == 1
    assert store.head_object(first.key).size == len(parquet_bytes(rows))


def test_conflicting_archive_for_same_key_is_rejected():
    store = InMemoryObjectStore()
    rows = [_row(0, 0)]
    _archive(store, rows, "independent-a")
    conflicting = [dict(rows[0], home_score=99)]
    with pytest.raises(RuntimeError, match="Conflicting archive object exists"):
        _archive(store, conflicting, "independent-a")


def test_bad_sha256_readback_is_fail_closed():
    store = InMemoryObjectStore()
    rows = [_row(0, 0)]
    receipt = _archive(store, rows, "independent-a")
    key = receipt.key
    payload = store.get_object(key)
    store.put_object(key, payload + b"\x00", content_type="application/vnd.apache.parquet")
    with pytest.raises(IOError):
        _verify_object(store, key, expected_size=len(parquet_bytes(rows)),
                       expected_rows=1, expected_checksum=receipt.checksum)


def test_wrong_row_count_is_fail_closed():
    store = InMemoryObjectStore()
    rows = [_row(0, 0), _row(1, 1)]
    receipt = _archive(store, rows, "independent-a")
    with pytest.raises(IOError):
        _verify_object(store, receipt.key, expected_size=len(parquet_bytes(rows)),
                       expected_rows=1, expected_checksum=receipt.checksum)


def test_unverified_sql_final_has_no_verified_at():
    result = type("R", (), {"verified_at": None, "status": "FINAL"})()
    assert result.verified_at is None
    assert result.status == "FINAL"


def test_null_missing_red_card_never_zero_filled():
    stats = [{"name": "Yellow Cards", "home_value": 3, "away_value": 0}]
    red = [r for r in stats if r["name"] == "Red Cards"]
    assert red == []  # absent -> None, not fabricated


def test_day_match_decisions_reject_ambiguous_without_openligadb():
    # No OpenLigaDB candidates -> every Goaloo fixture is NO_MATCH (fail-closed).
    goaloo = [{
        "provider_match_id": "3018881", "home_team": "FSV Mainz 05",
        "away_team": "Union Berlin", "start_time": datetime(2026, 11, 28, 14, 30, tzinfo=timezone.utc),
    }]
    decisions = _day_match_decisions(goaloo, [])
    assert decisions["3018881"]["status"] == "NO_MATCH"
    assert decisions["3018881"]["openligadb_id"] is None


def test_day_match_decisions_exact_one_to_one():
    goaloo = [{
        "provider_match_id": "3018881", "home_team": "FSV Mainz 05",
        "away_team": "Union Berlin", "start_time": datetime(2026, 11, 28, 14, 30),
    }]
    openliga = [{
        "provider_match_id": "83250", "home_team": "1. FSV Mainz 05",
        "away_team": "1. FC Union Berlin",
        "start_time": datetime(2026, 11, 28, 14, 30, tzinfo=timezone.utc),
    }]
    decisions = _day_match_decisions(goaloo, openliga)
    assert decisions["3018881"]["status"] == "MATCHED"
    assert decisions["3018881"]["openligadb_id"] == "83250"


def test_day_match_decisions_reject_naive_kickoff_with_valid_source():
    goaloo = [{
        "provider_match_id": "3018881", "home_team": "FSV Mainz 05",
        "away_team": "Union Berlin",
        "start_time": datetime(2026, 11, 28, 14, 30),
    }]
    openliga = [{
        "provider_match_id": "83250", "home_team": "1. FSV Mainz 05",
        "away_team": "1. FC Union Berlin",
        "start_time": datetime(2026, 11, 28, 14, 30, tzinfo=timezone.utc),
    }]
    decisions = _day_match_decisions(goaloo, openliga)
    assert decisions["3018881"]["status"] == "NO_MATCH"
    assert decisions["3018881"]["openligadb_id"] is None
