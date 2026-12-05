"""Offline-only V4.5 SQL -> immutable R2 archive rehearsal."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.jobs.verified_daily_archive import plan_verified_finals, rehearse_verified_archive
from app.models import ActiveMatch, ActiveStatistic, MatchResult
from app.storage.r2 import InMemoryObjectStore


DAY = date(2026, 12, 5)
START = datetime(2026, 12, 5, 17, 30, tzinfo=timezone.utc)


@pytest.fixture
def sql():
    engine = create_engine("sqlite:///:memory:")
    for cls in (ActiveMatch, MatchResult, ActiveStatistic):
        cls.__table__.create(engine)
    with Session(engine, expire_on_commit=False) as session:
        yield session
    engine.dispose()


def insert_fixture(sql, *, verified=True, status="FINISHED", score=(1, 1)):
    match = ActiveMatch(
        id=uuid4(), provider="openligadb", provider_match_id="83259",
        league_id="de.bl1", league_name="Bundesliga", season="2026-2027",
        home_team="Eintracht Frankfurt", away_team="SV Werder Bremen",
        start_time=START, status=status, expires_at=START + timedelta(hours=48),
    )
    sql.add(match)
    result = MatchResult(
        id=uuid4(), match_id=match.id, provider="openligadb",
        provider_result_id="openligadb-83259",
        home_score=score[0], away_score=score[1],
        status="FINAL", result_source="OpenLigaDB; ODbL-1.0",
        verified_at=START + timedelta(hours=3) if verified else None,
    )
    sql.add(result)
    sql.commit()
    return match, result


def test_unverified_single_source_is_never_archived(sql):
    insert_fixture(sql, verified=False)
    plan = plan_verified_finals(sql, DAY)
    assert plan["status"] == "NO_VERIFIED_FINALS"
    assert plan["plan_sha256"] is None
    assert plan["rejected"][0]["reason"] == "FINAL_NOT_INDEPENDENTLY_VERIFIED"
    report = rehearse_verified_archive(sql, DAY, approval_sha256="0" * 64)
    assert report["r2_put"] == "NOT_RUN"
    assert report["archive_status"] == "NOT_RUN"


def test_verified_result_requires_exact_approval_and_replays_in_memory(sql):
    insert_fixture(sql)
    plan = plan_verified_finals(sql, DAY)
    assert plan["status"] == "READY"
    assert plan["verified_results"] == 1
    assert plan["rows"][0]["technical_status"] == "NOT_PROVIDED"
    assert plan["rows"][0]["odds_status"] == "NOT_VERIFIED"
    store = InMemoryObjectStore()
    denied = rehearse_verified_archive(sql, DAY, approval_sha256="1" * 64, store=store)
    assert denied["archive_status"] == "NOT_RUN"
    assert store.list_objects("verified-match-results-v1/") == []
    first = rehearse_verified_archive(sql, DAY, approval_sha256=plan["plan_sha256"], store=store)
    second = rehearse_verified_archive(sql, DAY, approval_sha256=plan["plan_sha256"], store=store)
    assert first["archive_status"] == second["archive_status"] == "VERIFIED_IN_MEMORY"
    assert first["archive_sha256"] == second["archive_sha256"]
    assert first["archive_key"] == second["archive_key"]
    assert first["archive_rows"] == 1
    assert len(store.list_objects("verified-match-results-v1/")) == 1


def test_status_and_score_conflicts_fail_closed(sql):
    match, result = insert_fixture(sql)
    match.status = "SCHEDULED"
    sql.commit()
    assert plan_verified_finals(sql, DAY)["plan_sha256"] is None
    match.status = "FINISHED"
    result.verified_at = START - timedelta(minutes=1)
    sql.commit()
    assert plan_verified_finals(sql, DAY)["rejected"][0]["reason"] == "INVALID_VERIFICATION_TIME"
    result.verified_at = START + timedelta(hours=3)
    result.home_score = -1
    sql.commit()
    assert plan_verified_finals(sql, DAY)["rejected"][0]["reason"] == "INVALID_SCORE"


def test_technical_unverified_not_invented_and_production_store_rejected(sql):
    match, result = insert_fixture(sql)
    stat = ActiveStatistic(
        id=uuid4(), match_id=match.id, provider="goaloo", provider_match_id="83259",
        provider_statistic_id="corners", name="Corner Kicks", unit="count",
        period="ftstat", home_value=Decimal("5"), away_value=Decimal("3"),
        observed_at=START + timedelta(hours=2), verified_at=START + timedelta(hours=4),
        source_url="https://example.invalid/stat", licence="ODbL-1.0",
        permission_reference="https://example.invalid/licence",
        expires_at=START + timedelta(hours=48),
    )
    sql.add(stat)
    sql.commit()
    plan = plan_verified_finals(sql, DAY)
    assert plan["rows"][0]["technical_status"] == "PARTIAL"
    assert '"Corner Kicks"' in plan["rows"][0]["technical"]
    with pytest.raises(PermissionError, match="IN_MEMORY_ARCHIVE_ONLY"):
        rehearse_verified_archive(sql, DAY, approval_sha256=plan["plan_sha256"], store=object())
    stat.licence = "UNVERIFIED"
    sql.commit()
    invalid = plan_verified_finals(sql, DAY)
    assert invalid["status"] == "NO_VERIFIED_FINALS"
    assert invalid["rejected"][0]["reason"] == "TECHNICAL_CONFLICT_OR_PROVENANCE"


def test_daily_scope_requires_valid_bounds(sql):
    with pytest.raises(ValueError, match="INVALID_DAILY_ARCHIVE_SCOPE"):
        plan_verified_finals(sql, DAY, limit=0)
    with pytest.raises(ValueError, match="INVALID_DAILY_ARCHIVE_SCOPE"):
        plan_verified_finals(sql, "2026-12-05")
