"""Offline safety tests for guarded 2024-25 Turkish source-only batch."""
from datetime import date, timedelta
from copy import deepcopy

import pytest

from app.jobs import openfootball_tr_season_r2_backfill as batch
from app.providers import openfootball_tr as tr
from app.storage.r2 import InMemoryObjectStore


def fixture_payload():
    matches = []
    start = date(2024, 8, 9)
    for i in range(342):
        day = start + timedelta(days=i % 139)
        match = {
            "date": day.isoformat(), "time": "21:00",
            "team1": f"Synthetic Home {i}", "team2": f"Synthetic Away {i}",
        }
        if i < 338:
            match["score"] = {"ft": [i % 4, i % 3]}
        matches.append(match)
    return {"name": tr.SOURCE_NAME, "matches": matches}


def test_exact_pinned_source_shape_and_seven_day_plan():
    selected, report = batch.validate_and_plan(fixture_payload(), 0, 7)
    assert len(selected) == 7
    assert report["total_source_matches"] == 342
    assert report["total_source_days"] == 139
    assert report["matches_found"] == sum(len(rows) for _, rows in selected)
    assert report["r2_files_written"] == 0
    assert report["canonical_matches_written"] == 0


def test_immutable_r2_readback_reuse_and_no_fabrication():
    selected, _ = batch.validate_and_plan(fixture_payload(), 0, 2)
    store = InMemoryObjectStore()
    result = batch.upload_batch(selected, store=store)
    assert result["status"] == "SOURCE_ARCHIVE_VERIFIED"
    assert result["sha256_status"] == "VERIFIED_READBACK"
    assert result["r2_files_written"] == 4
    assert result["source_rows_archived"] > 0
    assert result["canonical_matches_written"] == 0
    assert all(len(entry["sha256"]) == 64 for entry in result["verified_r2_keys"])
    paths = [entry["key"] for entry in result["verified_r2_keys"]]
    assert all("/league=tr.1/" in key for key in paths)
    assert all(row["start_time_utc"] is None and not row["final_confirmed"]
               for row in store.read_parquet(paths[0]))
    second = batch.upload_batch(selected, store=store)
    assert second["r2_files_written"] == 0
    assert second["r2_files_reused"] == 4


def test_wrong_snapshot_or_unapproved_range_blocked():
    p = fixture_payload()
    p["matches"].pop()
    with pytest.raises(ValueError, match="SNAPSHOT_COUNT_CHANGED"):
        batch.validate_and_plan(p, 0, 7)
    for start, size in [(-1, 1), (139, 1), (0, 8), (0, 0)]:
        with pytest.raises(ValueError, match="BATCH_SCOPE_INVALID"):
            batch.validate_and_plan(fixture_payload(), start, size)


def test_preexisting_conflicting_object_refuses_overwrite():
    selected, _ = batch.validate_and_plan(fixture_payload(), 0, 1)
    day = selected[0][0]
    key = f"source_matches/season=2024-2025/league=tr.1/date={day.isoformat()}.parquet"
    store = InMemoryObjectStore()
    store.put_object(key, b"conflicting", content_type="text/plain")
    with pytest.raises(RuntimeError, match="Conflicting archive"):
        batch.upload_batch(selected, store=store)
    assert store.get_object(key) == b"conflicting"


def test_invalid_source_provenance_and_unqualified_status_blocked():
    selected, _ = batch.validate_and_plan(fixture_payload(), 0, 1)
    rows = deepcopy(selected[0][1])
    rows[0]["final_confirmed"] = True
    with pytest.raises(ValueError, match="PROVENANCE_OR_UTC"):
        batch.partitions(rows, selected[0][0])


def test_cli_requires_explicit_approval_before_network(capsys):
    for args in [["--live"], ["--dry-run", "--live"], ["--dry-run", "--batch-size", "7",
                                                     "--league", "de.bl1"]]:
        assert batch.main(args) == 2
        assert "BLOCKED" in capsys.readouterr().out
