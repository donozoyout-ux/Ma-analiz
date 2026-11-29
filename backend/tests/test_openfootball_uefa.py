"""Offline UCL evidence tests; fixtures are synthetic and never persisted."""
from datetime import date, datetime, timezone
from copy import deepcopy

import pytest

from app.providers.base import ProviderInvalidResponse, ProviderUnavailable
from app.providers import openfootball_uefa as ucl

AT = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)
DAY = date(2024, 9, 17)


def fixture(index, *, utc_date=None, score_ft=None):
    result = {
        "date": DAY.isoformat(),
        "time": "18:45" if index < 2 else "21:00",
        "team1": f"SYNTHETIC Home {index}",
        "team2": f"SYNTHETIC Away {index}",
        "score": {"ft": score_ft if score_ft is not None else [index, index + 1]},
    }
    if utc_date is not None:
        result["utcDate"] = utc_date
    return result


def payload(rows=None):
    return {"name": ucl.SOURCE_NAME, "matches": rows if rows is not None else [fixture(i) for i in range(6)]}


def test_six_score_rows_keep_uefa_identity_without_inventing_utc():
    rows = ucl.parse_uefa_cl(payload(), DAY, observed_at=AT, source_url=ucl.SOURCE_URL)
    assert len(rows) == 6
    assert len(set(row["record_fingerprint"] for row in rows)) == 6
    assert all(row["league_id"] == "uefa.cl" and row["league"] == "uefa.cl" for row in rows)
    assert all(row["season"] == "2024-2025" for row in rows)
    assert all(row["reported_score"] is not None for row in rows)
    assert all(row["start_time"] is None and "KICKOFF_TIMEZONE_NOT_DECLARED" in row["issues"] for row in rows)
    assert all(not row["final_confirmed"] and not row["source_final_confirmed"] for row in rows)
    assert all(row["source_url"] == ucl.SOURCE_URL and row["licence"] == "CC0-1.0" for row in rows)


def test_summary_never_calls_six_parsed_records_six_written(monkeypatch):
    monkeypatch.setattr(ucl, "fetch_uefa_cl_data", lambda season: payload())
    result = ucl.import_uefa_cl_day(DAY)
    assert result["status"] == "BLOCKED_MISSING_UTC_KICKOFF"
    assert result["matches_found"] == result["matches_parsed"] == 6
    assert result["full_time_scores_reported"] == 6
    assert result["kickoff_utc_missing"] == 6
    assert result["rows_normalized"] == 0
    assert result["records_written"] == 0
    assert result["r2_files_written"] == 0
    assert result["live_upload"] == "NOT_RUN"
    assert result["sha256_status"] == "SOURCE_FINGERPRINTS_ONLY_NOT_R2_CHECKSUM"


def test_explicit_utc_can_normalize_but_cannot_claim_final_or_persistence(monkeypatch):
    row = fixture(0, utc_date="2024-09-17T16:45:00Z")
    parsed = ucl.parse_uefa_cl(payload([row]), DAY, observed_at=AT, source_url=ucl.SOURCE_URL)
    assert parsed[0]["start_time"] == "2024-09-17T16:45:00+00:00"
    assert parsed[0]["status"] == "UNKNOWN" and parsed[0]["final_confirmed"] is False
    monkeypatch.setattr(ucl, "fetch_uefa_cl_data", lambda season: payload([row]))
    result = ucl.import_uefa_cl_day(DAY)
    assert result["status"] == "READ_ONLY_SOURCE_READY"
    assert result["rows_normalized"] == 1
    assert result["records_written"] == result["r2_files_written"] == 0


def test_invalid_utc_fails_closed():
    row = fixture(0, utc_date="2024-09-17T18:45:00")
    with pytest.raises(ProviderInvalidResponse, match="OPENFOOTBALL_UTC_DATE_INVALID"):
        ucl.parse_uefa_cl(payload([row]), DAY, observed_at=AT, source_url=ucl.SOURCE_URL)


@pytest.mark.parametrize("season", ["2023-24", "2025-26", "", "2024-2026"])
def test_unreviewed_season_rejected_without_network(season):
    with pytest.raises(ValueError, match="UNREVIEWED"):
        ucl.uefa_cl_source_url(season)


def test_different_competition_and_source_url_rejected():
    with pytest.raises(ProviderInvalidResponse):
        ucl.parse_uefa_cl({"name": "German Bundesliga 2024/25", "matches": []}, DAY, observed_at=AT, source_url=ucl.SOURCE_URL)
    with pytest.raises(ValueError, match="NOT_ALLOWLISTED"):
        ucl.parse_uefa_cl(payload([]), DAY, observed_at=AT, source_url="https://somewhere.invalid/uefa.cl.json")


def test_duplicate_identity_blocks_before_persistence():
    row = fixture(0)
    with pytest.raises(ProviderInvalidResponse, match="DUPLICATE_SOURCE_FINGERPRINT"):
        ucl.parse_uefa_cl(payload([row, deepcopy(row)]), DAY, observed_at=AT, source_url=ucl.SOURCE_URL)


def test_invalid_scores_and_teams_rejected():
    for row in [fixture(0, score_ft=[True, 2]), fixture(0, score_ft=[-1, 3]), {**fixture(0), "team1": ""}]:
        with pytest.raises(ProviderInvalidResponse):
            ucl.parse_uefa_cl(payload([row]), DAY, observed_at=AT, source_url=ucl.SOURCE_URL)


def test_source_policy_stops_automatic_download(monkeypatch):
    from app.providers.source_policy import SOURCES
    monkeypatch.setitem(SOURCES["openfootball_uefa"], "download_enabled", False)
    with pytest.raises(ProviderUnavailable, match="OPENFOOTBALL_SOURCE_POLICY_BLOCKED"):
        ucl.fetch_uefa_cl_data("2024-25")


def test_unavailable_source_does_not_report_a_success(monkeypatch):
    def denied(_season):
        raise ProviderUnavailable("OPENFOOTBALL_SOURCE_POLICY_BLOCKED")
    monkeypatch.setattr(ucl, "fetch_uefa_cl_data", denied)
    result = ucl.import_uefa_cl_day(DAY)
    assert result["status"] == "SOURCE_BLOCKED"
    assert result["matches_parsed"] == result["records_written"] == result["r2_files_written"] == 0
    assert result["live_upload"] == "NOT_RUN"


def test_missing_observation_timezone_rejected():
    with pytest.raises(ValueError, match="OBSERVATION_MUST_HAVE_TIMEZONE"):
        ucl.parse_uefa_cl(payload(), DAY, observed_at=AT.replace(tzinfo=None), source_url=ucl.SOURCE_URL)


def test_stable_fingerprint_and_day_filter():
    original = ucl.parse_uefa_cl(payload(), DAY, observed_at=AT, source_url=ucl.SOURCE_URL)
    later = ucl.parse_uefa_cl(payload(), DAY, observed_at=datetime(2026,11,30,tzinfo=timezone.utc), source_url=ucl.SOURCE_URL)
    assert [x["record_fingerprint"] for x in original] == [x["record_fingerprint"] for x in later]
    assert ucl.parse_uefa_cl(payload(), date(2024,9,18), observed_at=AT, source_url=ucl.SOURCE_URL) == []
