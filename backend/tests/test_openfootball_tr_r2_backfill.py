"""Offline Turkish Süper Lig CC0 source/parquet QA. All fixture teams synthetic."""
from copy import deepcopy
from datetime import date
import json
from types import SimpleNamespace

import pytest

from app.jobs import openfootball_tr_r2_backfill as job
from app.providers import openfootball_tr as tr
from app.providers.base import ProviderInvalidResponse, ProviderUnavailable
from app.storage.r2 import InMemoryObjectStore


def payload(*, scored=True):
    a = {
        "round": "Matchday 1", "date": "2024-08-09", "time": "21:00",
        "team1": "Synthetic Team A", "team2": "Synthetic Team B",
    }
    if scored:
        a["score"] = {"ft": [2, 1]}
    return {"name": tr.SOURCE_NAME, "matches": [a]}


def rows(*, scored=True):
    return tr.parse_day(payload(scored=scored), job.PILOT_DAY)


def test_turkish_league_identity_never_bundesliga_or_goaloo():
    found = rows()
    assert len(found) == 1
    assert found[0]["league_id"] == "tr.1"
    assert found[0]["season"] == "2024-2025"
    assert found[0]["source_score_ft"] == [2, 1]
    assert len(found[0]["source_fingerprint"]) == 64
    assert found[0]["licence"] == "CC0-1.0"
    assert found[0]["start_time_utc"] is None
    assert found[0]["utc_kickoff_verified"] is False
    assert found[0]["final_confirmed"] is False
    assert found[0]["source_time_raw"] == "21:00"


def test_read_only_source_summary_is_not_a_write():
    p = tr.source_summary(payload())
    assert p["status"] == "SOURCE_READ_ONLY"
    assert p["fixtures"] == p["source_ft_score_rows"] == 1
    assert p["r2_files_written"] == 0 and p["live_upload"] == "NOT_RUN"


def test_one_day_dry_run_reports_actual_source_match_and_score():
    data = job.plan(rows())
    assert data["matches_found"] == data["source_scores_found"] == 1
    assert data["r2_files_written"] == 0
    assert len(data["target_keys"]) == 2
    assert data["target_keys"][0] == "source_matches/season=2024-2025/league=tr.1/date=2024-08-09.parquet"


def test_one_day_two_immutable_partitions_verify_readback_and_reuse():
    store = InMemoryObjectStore()
    first = job.archive_one_day(rows(), store=store)
    assert first["r2_files_written"] == 2
    assert first["r2_files_reused"] == 0
    assert first["source_rows_archived"] == 2
    assert first["sha256_status"] == "VERIFIED_READBACK"
    assert first["canonical_matches_written"] == first["canonical_results_written"] == 0
    assert all(len(item["sha256"]) == 64 for item in first["verified_r2_keys"])
    before = {d: store.get_object(job.target_key(d)) for d in job.DATASETS}
    assert all(len(store.read_parquet(job.target_key(d))) == 1 for d in job.DATASETS)
    assert store.read_parquet(job.target_key("source_matches"))[0]["start_time_utc"] is None
    assert store.read_parquet(job.target_key("source_results"))[0]["result_status"] == "SOURCE_FT_SCORE_UNVERIFIED"
    again = job.archive_one_day(rows(), store=store)
    assert again["r2_files_written"] == 0
    assert again["r2_files_reused"] == 2
    assert {d: store.get_object(job.target_key(d)) for d in job.DATASETS} == before


def test_no_result_file_when_no_reported_score():
    store = InMemoryObjectStore()
    report = job.archive_one_day(rows(scored=False), store=store)
    assert report["matches_found"] == 1
    assert report["source_scores_found"] == 0
    assert report["r2_files_written"] == 1
    assert store.head_object(job.target_key("source_results")) is None
    assert store.read_parquet(job.target_key("source_matches"))[0]["final_confirmed"] is False


def test_conflicting_preexisting_content_cannot_be_overwritten():
    store = InMemoryObjectStore()
    k = job.target_key("source_matches")
    store.put_object(k, b"not-original-parquet", content_type="text/plain")
    with pytest.raises(RuntimeError, match="Conflicting archive object"):
        job.archive_one_day(rows(), store=store)
    assert store.get_object(k) == b"not-original-parquet"
    assert store.head_object(job.target_key("source_results")) is None


def test_invalid_provenance_utc_or_league_is_blocked():
    for key, value in [
        ("league_id", "de.bl1"), ("season", "2025-2026"),
        ("source_url", "https://wrong.invalid/"), ("start_time_utc", "2024-08-09T18:00:00Z"),
        ("final_confirmed", True), ("source_score_ft", [True, 1])
    ]:
        data = rows()
        data[0][key] = value
        with pytest.raises(job.TrArchiveBlocked):
            job.source_partitions(data)


def test_duplicate_matches_and_invalid_score_are_rejected():
    row = payload()["matches"][0]
    with pytest.raises(ProviderInvalidResponse, match="DUPLICATE"):
        tr.parse_day({"name": tr.SOURCE_NAME, "matches": [row, deepcopy(row)]}, job.PILOT_DAY)
    wrong = payload()
    wrong["matches"][0]["score"]["ft"] = [True, 3]
    with pytest.raises(ProviderInvalidResponse, match="SCORE_INVALID"):
        tr.parse_day(wrong, job.PILOT_DAY)


def test_unreviewed_seasons_and_tz_are_never_guessed():
    with pytest.raises(ValueError, match="UNREVIEWED"):
        tr.canonical_season("2025-2026")
    other = payload()
    other["matches"][0]["utcDate"] = "2024-08-09T18:00:00Z"
    with pytest.raises(ProviderInvalidResponse, match="UTC_SCHEMA"):
        tr.parse_day(other, job.PILOT_DAY)


def test_source_policy_can_block_download_without_network(monkeypatch):
    from app.providers.source_policy import SOURCES
    monkeypatch.setitem(SOURCES["openfootball_tr"], "download_enabled", False)
    with pytest.raises(ProviderUnavailable, match="POLICY_BLOCKED"):
        tr.fetch_source()


def test_cli_rejects_unreviewed_scope_or_missing_approval(capsys):
    for args in [
        ["--live"],
        ["--live", "--approval", job.APPROVAL, "--date", "2024-08-10"],
        ["--dry-run", "--league", "de.bl1"],
        ["--live", "--dry-run"],
    ]:
        assert job.main(args) == 2
        output = json.loads(capsys.readouterr().out)
        assert output["status"] == "BLOCKED" and output["live_upload"] == "NOT_RUN"


def test_cli_dry_run_counts_source_not_just_requested_scope(monkeypatch, capsys):
    monkeypatch.setattr(job, "fetch_source", lambda season: payload())
    assert job.main(["--dry-run"]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["pilot"]["matches_found"] == 1
    assert output["pilot"]["source_scores_found"] == 1
    assert output["source_season_summary"]["fixtures"] == 1
    assert output["pilot"]["r2_files_written"] == 0


def test_cli_live_uses_inmemory_test_store_and_reports_readback(monkeypatch, capsys):
    store = InMemoryObjectStore()
    monkeypatch.setattr(job, "fetch_source", lambda season: payload())
    monkeypatch.setattr(job, "R2ObjectStore", lambda settings: store)
    monkeypatch.setattr(job, "get_settings", lambda: SimpleNamespace(r2_configuration_issues=()))
    assert job.main(["--live", "--approval", job.APPROVAL]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["r2_files_written"] == 2
    assert report["live_upload"] == "SOURCE_ONLY_VERIFIED"
    assert len(store.read_parquet(job.target_key("source_results"))) == 1
