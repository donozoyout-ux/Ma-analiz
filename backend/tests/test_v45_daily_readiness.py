"""Read-only readiness inspector for day-scoped Bundesliga result archives."""
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.jobs import v45_daily_readiness as job
from app.models import ActiveMatch, MatchResult, ActiveStatistic


@pytest.fixture
def sql():
    engine = create_engine("sqlite:///:memory:")
    for cls in (ActiveMatch, MatchResult, ActiveStatistic):
        cls.__table__.create(engine)
    with Session(engine, expire_on_commit=False) as session:
        yield session
    engine.dispose()


def make_match(sql, *, status="SCHEDULED", final=False, verified=False):
    kickoff = datetime(2026, 12, 5, 17, 30, tzinfo=timezone.utc)
    match = ActiveMatch(id=uuid4(), provider="openligadb", provider_match_id="83259",
                        league_id="de.bl1", season="2026-2027",
                        home_team="Eintracht Frankfurt", away_team="SV Werder Bremen",
                        start_time=kickoff, status=status, expires_at=kickoff + timedelta(hours=48))
    sql.add(match)
    if final:
        sql.add(MatchResult(id=uuid4(), match_id=match.id, provider="openligadb",
                            provider_result_id="openligadb-83259",
                            home_score=2, away_score=1, status="FINAL", result_source="ODbL-1.0",
                            verified_at=kickoff + timedelta(hours=3) if verified else None))
    sql.commit()
    return match


def test_scheduled_fixture_does_not_manufacture_final_or_stats(sql):
    match = make_match(sql)
    report = job.inspect_daily_readiness(sql, date(2026, 12, 5), provider_match_id="83259")
    assert report["status"] == "READ_ONLY_CHECKED"
    assert report["matches"] == 1 and report["finished"] == 0
    row = report["rows"][0]
    assert row["match_id"] == str(match.id)
    assert row["score_status"] == "NO_RESULT"
    assert row["home_score"] is row["away_score"] is None
    assert row["technical_status"] == "NOT_PROVIDED"
    assert report["sql_writes"] == 0 and report["r2_put"] == "NOT_RUN"


def test_final_sql_marker_is_not_independent_evidence(sql):
    make_match(sql, status="FINISHED", final=True, verified=True)
    report = job.inspect_daily_readiness(sql, date(2026, 12, 5))
    assert report["finished"] == 1
    assert report["results_with_scores"] == 1
    assert report["sql_verified_markers_not_independent_proof"] == 1
    assert report["rows"][0]["score_status"] == "FINAL_MARKED_VERIFIED_IN_SQL_PROOF_REQUIRED"
    assert report["model_publication"] == "NOT_RUN"


def test_sql_only_final_is_not_verified(sql):
    make_match(sql, status="FINISHED", final=True, verified=False)
    report = job.inspect_daily_readiness(sql, date(2026, 12, 5))
    assert report["rows"][0]["score_status"] == "FINAL_SINGLE_SOURCE_OR_UNPROVEN"
    assert report["sql_verified_markers_not_independent_proof"] == 0


def test_missing_dedicated_database_prevents_cli_connection(monkeypatch, capsys):
    monkeypatch.delenv("V45_READ_DATABASE_URL", raising=False)
    assert job.main(["--day", "2026-12-05"]) == 2
    assert "READ_ONLY_DATABASE_URL_REQUIRED" in capsys.readouterr().out


def test_invalid_scope_rejected_without_reads(sql):
    with pytest.raises(ValueError, match="INVALID_PROVIDER_MATCH_ID"):
        job.inspect_daily_readiness(sql, date(2026, 12, 5), provider_match_id="../x")
    with pytest.raises(ValueError, match="INVALID_READINESS_SCOPE"):
        job.inspect_daily_readiness(sql, date(2026, 12, 5), max_matches=0)
