"""Bounded Bundesliga archive: only independently proven results, no deletion."""
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from uuid import uuid4

import pytest
from sqlalchemy import JSON, create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.jobs.bundesliga_verified_batch_archive import run, BatchArchiveBlocked
from app.jobs.independent_result_persistence import PRIMARY_POLICY, SECONDARY_POLICY
from app.models import ActiveMatch, ArchiveJob, MatchResult, SystemSetting
from app.storage import archive
from app.storage.archive import archive_partition, SQLArchiveTracker
from app.storage.r2 import InMemoryObjectStore

DAY = date(2026, 8, 28)
KICKOFF = datetime(2026, 8, 28, 18, 30, tzinfo=timezone.utc)
NOW = KICKOFF + timedelta(days=2)
OBSERVED = KICKOFF + timedelta(hours=2)


@pytest.fixture
def setup(monkeypatch):
    class ArchiveClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return OBSERVED.astimezone(tz)

    monkeypatch.setattr(archive, "datetime", ArchiveClock)
    column = SystemSetting.__table__.c.value
    monkeypatch.setattr(column, "type", column.type.with_variant(JSON(), "sqlite"))
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    for model in (ActiveMatch, MatchResult, ArchiveJob, SystemSetting):
        model.__table__.create(engine)
    with Session(engine, expire_on_commit=False) as db:
        match = ActiveMatch(id=uuid4(), provider="openligadb", provider_match_id="83156",
            league_id="de.bl1", season="2026-2027", league_name="Bundesliga",
            home_team="FC Bayern München", away_team="VfB Stuttgart",
            start_time=KICKOFF, status="FINISHED",
            last_updated_at=OBSERVED,
            expires_at=KICKOFF+timedelta(hours=32))
        db.add(match)
        db.flush()
        result = MatchResult(match_id=match.id, provider="openligadb",
            home_score=5, away_score=1, status="FINAL",
            result_source="OpenLigaDB", verified_at=OBSERVED, updated_at=OBSERVED)
        db.add(result)
        db.commit()
        store = InMemoryObjectStore()
        yield db, store, match, result
    engine.dispose()


def add_proof(db, store, match, result):
    row = {"match_id": str(match.id), "result_id": str(result.id),
        "decision": "EXACT_IDENTITIES_AND_FINAL_SCORE_AGREE",
        "openligadb_match_id": "83156", "football_data_match_id": "565776",
        "league": "de.bl1", "season": "2026-2027",
        "source_1": PRIMARY_POLICY, "source_2": SECONDARY_POLICY,
        "openligadb_observed_at": OBSERVED.isoformat(),
        "football_data_observed_at": OBSERVED.isoformat(),
        "verified_at": OBSERVED.isoformat(),
        "utc_kickoff": KICKOFF.isoformat(), "home_score": 5, "away_score": 1}
    return archive_partition(store, dataset="verification-evidence", season="2026-2027",
        league="de.bl1", day=DAY, rows=[row], part="independent-ci-example",
        tracker=SQLArchiveTracker(db), retries=1)


def test_without_independent_proof_is_held_without_writes(setup):
    db, store, match, result = setup
    out = run(db, store, day=DAY, now=NOW)
    assert out["status"] == "PARTIAL" and out["held"] == 1
    assert out["results"][0]["reason"] == "ONE_INDEPENDENT_EVIDENCE_REQUIRED"
    assert not db.scalars(select(ArchiveJob)).all()
    assert result.verified_at is not None


def test_proven_fixture_dry_run_prepares_only_matching_parts(setup):
    db, store, match, result = setup
    add_proof(db, store, match, result)
    out = run(db, store, day=DAY, now=NOW)
    assert out["status"] == "DRY_RUN_READY" and out["archived"] == 0
    assert out["results"][0]["status"] == "DRY_RUN_READY"
    assert {p["dataset"] for p in out["results"][0]["parts"]} == {"matches", "results"}
    assert len(db.scalars(select(ArchiveJob)).all()) == 1
    assert out["sql_delete"] is False


def test_live_requires_explicit_approval(setup):
    db, store, match, result = setup
    with pytest.raises(BatchArchiveBlocked, match="EXPLICIT_BATCH_APPROVAL_REQUIRED"):
        run(db, store, day=DAY, now=NOW, live=True)


def test_live_writes_two_verified_parts_and_history_reads_5_1(setup):
    db, store, match, result = setup
    add_proof(db, store, match, result)
    original = result.verified_at
    out = run(db, store, day=DAY, now=NOW, live=True,
              approval="ARCHIVE_VERIFIED_BATCH_ONLY")
    assert out["status"] == "SUCCESS" and out["archived"] == 1, out["results"][0].get("reason", out["status"])
    receipt = out["results"][0]
    assert receipt["status"] == "ARCHIVED_AND_HISTORY_READBACK_VERIFIED"
    assert {r["dataset"] for r in receipt["receipts"]} == {"matches", "results"}
    for part in receipt["receipts"]:
        assert part["rows"] == 1
        assert sha256(store.get_object(part["key"])).hexdigest() == part["sha256"]
    assert len(db.scalars(select(ArchiveJob)).all()) == 3
    from app.api.match_center import detail_view
    assert detail_view(db, match.id, source="history", now=NOW, store=store)["statistics"] == []
    assert result.verified_at == original
    assert out["result_updates"] == 0 and out["sql_delete"] is False
    retry = run(db, store, day=DAY, now=NOW, live=True,
                approval="ARCHIVE_VERIFIED_BATCH_ONLY")
    assert retry["status"] == "SUCCESS" and retry["archived"] == 1
    assert retry["results"][0]["receipts"] == receipt["receipts"]
    assert len(db.scalars(select(ArchiveJob)).all()) == 3


def test_proof_conflicting_score_is_held(setup):
    db, store, match, result = setup
    add_proof(db, store, match, result)
    result.home_score = 4
    db.commit()
    out = run(db, store, day=DAY, now=NOW, live=True,
              approval="ARCHIVE_VERIFIED_BATCH_ONLY")
    assert out["status"] == "PARTIAL" and out["archived"] == 0
    assert out["results"][0]["reason"] == "INDEPENDENT_EVIDENCE_SQL_CONFLICT"
    assert len(db.scalars(select(ArchiveJob)).all()) == 1


@pytest.mark.parametrize("damage", ["checksum", "row_count", "future_verification"])
def test_bad_evidence_never_archives_or_removes_sql(setup, damage):
    db, store, match, result = setup
    receipt = add_proof(db, store, match, result)
    job = db.scalar(select(ArchiveJob))
    if damage == "checksum":
        store.put_object(receipt.key, b"corrupt", content_type="application/octet-stream")
    elif damage == "row_count":
        job.row_count = 2
    else:
        job.verified_at = NOW + timedelta(seconds=1)
    db.commit()
    out = run(db, store, day=DAY, now=NOW, live=True,
              approval="ARCHIVE_VERIFIED_BATCH_ONLY")
    assert out["held"] == 1 and out["archived"] == 0
    assert out["sql_delete"] is False
    assert db.get(ActiveMatch, match.id) is not None
    assert db.get(MatchResult, result.id) is not None
    assert len(db.scalars(select(ArchiveJob)).all()) == 1


def test_no_unbounded_batch(setup):
    db, store, match, result = setup
    with pytest.raises(BatchArchiveBlocked, match="BATCH_LIMIT_EXCEEDED"):
        run(db, store, day=DAY, limit=11, now=NOW)


def test_absent_day_reports_zero_writes(setup):
    db, store, match, result = setup
    from app.jobs.bundesliga_final_reconciliation import reconcile

    day = date(2026, 8, 29)
    out = run(db, store, day=day, now=NOW)
    assert out["status"] == "NO_ELIGIBLE_FINALS"
    assert out["processed"] == 0 and out["archived"] == 0
    planned = reconcile(db, store, day=day, now=NOW)
    assert planned["status"] == "NO_ELIGIBLE_FINALS"
    assert planned["results"] == [] and planned["sql_delete"] is False


def test_reconciliation_requires_agreement_and_replays_without_new_objects(setup, monkeypatch):
    from fastapi import Response
    from app.api import match_center
    from app.jobs.bundesliga_final_reconciliation import reconcile
    from app.jobs.independent_result_persistence import VerificationBlocked
    from test_independent_result_persistence import evidence

    db, store, match, result = setup
    result.verified_at = None
    match.round = "1. Spieltag"
    db.commit()
    # The test changes round after fixture creation. Keep its SQL timestamp
    # in the same simulated observation window as the original insert.
    match.last_updated_at = OBSERVED
    db.commit()
    primary, secondary = evidence()
    for row in (*primary, *secondary):
        row["observed_at"] = NOW.isoformat()
    calls = []
    def collect(day, matchday, *, now):
        calls.append((day, matchday))
        return primary, secondary

    assert reconcile(db, collector=collect, now=NOW, day=DAY)["results"][0]["status"] == "DRY_RUN_MATCHED"
    assert store.list_objects() == [] and result.verified_at is None
    with pytest.raises(VerificationBlocked, match="SOURCE_TERMS"):
        reconcile(db, store, collector=collect, now=NOW, day=DAY, dry_run=False,
                  approval="BUNDESLIGA_FINAL_RECONCILIATION")

    kwargs = {"now": NOW, "day": DAY, "collector": collect, "dry_run": False,
              "approval": "BUNDESLIGA_FINAL_RECONCILIATION", "source_terms_reviewed": True}
    secondary[0]["reported_score"] = [4, 1]
    assert reconcile(db, store, **kwargs)["status"] == "PARTIAL"
    assert store.list_objects() == [] and result.verified_at is None
    secondary[0]["reported_score"] = [5, 1]
    first = reconcile(db, store, **kwargs)
    assert first["results"][0]["status"] == "ARCHIVED_AND_HISTORY_READBACK_VERIFIED", first
    assert len(store.list_objects()) == 3
    retry = reconcile(db, store, **kwargs)
    assert retry == first and len(store.list_objects()) == 3
    assert calls == [(DAY, 1)] * 3

    class StatusClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz)

    monkeypatch.setattr(match_center, "datetime", StatusClock)
    monkeypatch.setattr(match_center, "store_factory", lambda: store)
    rows = {row["league_id"]: row for row in match_center.pipeline_status(Response(), db)["leagues"]}
    assert len(rows) == 7
    assert rows["de.bl1"]["sql_ingest"] == 1
    assert rows["de.bl1"]["independent_final"] == rows["de.bl1"]["r2_archived"] == "VERIFIED_SAMPLE"
    assert rows["tr.1"]["blocked"] == "BLOCKED_SOURCE_LICENSE"
    result_part = next(part for part in first["results"][0]["receipts"] if part["dataset"] == "results")
    store.put_object(result_part["key"], b"corrupt", content_type="application/octet-stream")
    failed = match_center.pipeline_status(Response(), db)["leagues"][0]
    assert failed["independent_final"] == "VERIFIED_SAMPLE"
    assert failed["r2_archived"] == "NOT_OBSERVED"
    assert failed["blocked"] == "EVIDENCE_OR_ARCHIVE_UNAVAILABLE"

def test_reconciliation_source_failure_is_cached_and_keeps_read_only_transaction(setup, monkeypatch):
    from datetime import timedelta
    from unittest.mock import Mock

    from app.jobs.bundesliga_final_reconciliation import reconcile
    from app.providers.football_data_org import FootballDataFailure

    db, store, match, result = setup
    result.verified_at = None
    match.round = "1. Spieltag"
    other = ActiveMatch(provider="openligadb", provider_match_id="83157",
                        league_id=match.league_id, league_name=match.league_name, season=match.season,
                        home_team="Other Home", away_team="Other Away", start_time=match.start_time,
                        status="FINISHED", round=match.round,
                        expires_at=NOW + timedelta(hours=1))
    db.add(other)
    db.flush()
    db.add(MatchResult(match_id=other.id, provider="openligadb", status="FINAL",
                       result_source="OpenLigaDB", home_score=1, away_score=0))
    db.commit()
    rollback = Mock(side_effect=AssertionError("Dry-run must preserve the caller transaction"))
    monkeypatch.setattr(db, "rollback", rollback)
    collector = Mock(side_effect=FootballDataFailure("FOOTBALL_DATA_TOKEN_NOT_CONFIGURED"))

    report = reconcile(db, store, now=NOW, day=DAY, collector=collector)

    assert report["status"] == "PARTIAL"
    assert [row["reason"] for row in report["results"]] == ["FOOTBALL_DATA_TOKEN_NOT_CONFIGURED"] * 2
    collector.assert_called_once()
    rollback.assert_not_called()


def test_reconciliation_rejects_more_than_ten_candidates_before_source_access():
    from unittest.mock import Mock

    from app.jobs.bundesliga_final_reconciliation import reconcile
    from app.jobs.independent_result_persistence import VerificationBlocked

    db = Mock()
    db.execute.return_value.all.return_value = [None] * 11
    collector = Mock()
    with pytest.raises(VerificationBlocked, match="RECONCILIATION_SCOPE_OVERFLOW"):
        reconcile(db, now=NOW, day=DAY, collector=collector)
    collector.assert_not_called()
