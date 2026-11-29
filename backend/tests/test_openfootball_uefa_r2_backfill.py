"""Offline immutable R2 source pilot tests: no network or production credentials."""
import json
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from app.jobs import openfootball_uefa_r2_backfill as job
from app.providers.openfootball_uefa import parse_uefa_cl, SOURCE_NAME, SOURCE_URL
from app.storage.r2 import InMemoryObjectStore


def six_rows():
    payload = {"name": SOURCE_NAME, "matches": [{
        "date": "2024-09-17", "time": "18:45" if index < 2 else "21:00",
        "team1": f"Synthetic home {index}", "team2": f"Synthetic away {index}",
        "score": {"ft": [index, index+1]},
    } for index in range(6)]}
    return parse_uefa_cl(
        payload, date(2024, 9, 17), source_url=SOURCE_URL,
        observed_at=datetime(2026, 11, 29, tzinfo=timezone.utc),
    )


def test_dry_run_contains_actual_six_source_rows_but_zero_writes():
    output = job.dry_run(six_rows())
    assert output["status"] == "DRY_RUN"
    assert output["matches_found"] == output["source_full_time_scores"] == 6
    assert output["r2_files_written"] == 0
    assert output["independent_finals_verified"] == output["utc_kickoff_verified"] == 0
    assert output["live_upload"] == "NOT_RUN"
    assert len(output["target_keys"]) == 2
    assert "source_matches" in output["target_keys"][0]
    assert "source_results" in output["target_keys"][1]


def test_real_inmemory_archive_writes_two_immutable_verified_partitions():
    store = InMemoryObjectStore()
    report = job.archive_one_day(six_rows(), store=store)
    assert report["status"] == "LIVE_SOURCE_ARCHIVE_VERIFIED"
    assert report["r2_files_written"] == 2
    assert report["r2_files_reused"] == 0
    assert report["source_rows_archived"] == 12
    assert report["canonical_matches_written"] == report["canonical_results_written"] == 0
    assert report["sha256_status"] == "VERIFIED_READBACK"
    assert all(x["rows"] == 6 and len(x["sha256"]) == 64 for x in report["verified_r2_keys"])
    for key in job.DATASETS:
        rows = store.read_parquet(job.target_key(key))
        assert len(rows) == 6
        assert all(x["league_id"] == "uefa.cl" and x["start_time_utc"] is None for x in rows)
        assert all(x["final_confirmed"] is False for x in rows)
    assert all(x["result_status"] == "SOURCE_FT_SCORE_UNVERIFIED" for x in store.read_parquet(job.target_key("source_results")))


def test_repeat_same_day_is_idempotent_and_does_not_overwrite():
    store = InMemoryObjectStore()
    first = job.archive_one_day(six_rows(), store=store)
    raw_before = {d: store.get_object(job.target_key(d)) for d in job.DATASETS}
    second = job.archive_one_day(six_rows(), store=store)
    assert first["r2_files_written"] == 2
    assert second["r2_files_written"] == 0
    assert second["r2_files_reused"] == 2
    assert {d: store.get_object(job.target_key(d)) for d in job.DATASETS} == raw_before


def test_existing_conflicting_source_partition_is_never_overwritten():
    store = InMemoryObjectStore()
    key = job.target_key("source_matches")
    store.put_object(key, b"malicious-or-old-content", content_type="application/octet-stream")
    with pytest.raises(RuntimeError, match="Conflicting archive object exists"):
        job.archive_one_day(six_rows(), store=store)
    assert store.get_object(key) == b"malicious-or-old-content"
    assert store.head_object(job.target_key("source_results")) is None


def test_cannot_archive_wrong_league_unsupported_day_or_fake_final():
    for field, value in [
        ("league_id", "de.bl1"),
        ("season", "2025-2026"),
        ("source_date", "2024-09-18"),
        ("start_time", "2024-09-17T16:45:00Z"),
        ("final_confirmed", True),
        ("reported_score", [True, 2]),
    ]:
        rows = six_rows()
        rows[0][field] = value
        with pytest.raises(job.SourceArchiveBlocked):
            job.source_partitions(rows)


def test_live_cli_explicit_scope_and_approval_required(capsys):
    for args in [
        ["--live"],
        ["--dry-run", "--live"],
        ["--dry-run", "--league", "de.bl1"],
        ["--live", "--approval", job.APPROVAL, "--date", "2024-09-18"],
    ]:
        assert job.main(args) == 2
        report = json.loads(capsys.readouterr().out.strip())
        assert report["status"] == "BLOCKED"


def test_cli_dry_run_fetches_data_not_just_a_scope_plan(monkeypatch, capsys):
    rows = six_rows()
    monkeypatch.setattr(job, "fetch_uefa_cl_data", lambda s: {"name": SOURCE_NAME, "matches": [
        {"date": x["source_date"], "time": x["source_time_raw"], "team1": x["home_team"],
         "team2": x["away_team"], "score": {"ft": x["reported_score"]}}
        for x in rows
    ]})
    assert job.main(["--dry-run"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["matches_found"] == 6 and report["source_full_time_scores"] == 6
    assert report["r2_files_written"] == 0


def test_cli_live_performs_source_only_r2_write_using_injected_store(monkeypatch, capsys):
    rows = six_rows()
    monkeypatch.setattr(job, "fetch_uefa_cl_data", lambda s: {"name": SOURCE_NAME, "matches": [
        {"date": x["source_date"], "time": x["source_time_raw"], "team1": x["home_team"],
         "team2": x["away_team"], "score": {"ft": x["reported_score"]}}
        for x in rows
    ]})
    store = InMemoryObjectStore()
    monkeypatch.setattr(job, "R2ObjectStore", lambda settings: store)
    monkeypatch.setattr(job, "get_settings", lambda: SimpleNamespace(r2_configuration_issues=()))
    assert job.main(["--live", "--approval", job.APPROVAL]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["live_upload"] == "SOURCE_ONLY_VERIFIED"
    assert report["r2_files_written"] == 2
    assert report["sql_ledger"] == "NOT_RUN_SOURCE_ONLY_R2"
    assert len(store.read_parquet(job.target_key("source_matches"))) == 6
