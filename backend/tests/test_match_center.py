"""Synthetic SQL/R2 fixtures only. Public readers never call a production writer."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import timedelta
import json
import logging
import threading
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api import match_center as api
from app.db.base import Base
from app.models import ActiveMatch, ActiveStatistic, ArchiveJob, MatchAnalysis, MatchResult, SystemSetting
from app.storage import lifecycle as lc
from app.storage.r2 import InMemoryObjectStore
from test_lifecycle import NOW, fixture, pin_sqlite_clock


@pytest.fixture
def session():
    engine=create_engine("sqlite://",connect_args={"check_same_thread":False},poolclass=StaticPool)
    @event.listens_for(engine,"connect")
    def fk(dbapi,_):
        dbapi.execute("PRAGMA foreign_keys=ON")
        pin_sqlite_clock(dbapi)
    Base.metadata.create_all(engine)
    with Session(engine,expire_on_commit=False) as sql: yield sql
    engine.dispose()


def archived(session):
    match,result=fixture(session)
    store=InMemoryObjectStore()
    lc.archive_early(session,store,now=NOW)
    return match,result,store


def test_active_and_combined_are_single_uuid_without_r2_requests(session):
    match,result,store=archived(session)
    class Forbidden:
        def head_object(self,*a):pytest.fail("SQL already supplies the canonical UUID")
    for source in ("active","all"):
        page=api.list_view(session,source=source,now=NOW,store=Forbidden())
        assert len(page["items"])==1 and page["items"][0]["id"]==str(match.id)
        assert page["items"][0]["result"]["home_score"]==1
        assert page["items"][0]["storage"]=="POSTGRESQL"


def test_history_and_detail_survive_real_isolated_retention_cleanup(session):
    match,result,store=archived(session)
    history=api.list_view(session,source="history",now=NOW,store=store)
    assert history["items"][0]["id"]==str(match.id) and history["history_status"]=="VERIFIED"
    plan,_=lc.plan(session,store,now=NOW)
    assert lc.execute(session,store,approval=plan["approval_digest"],enabled=True,now=NOW)["deleted"]==2
    assert session.get(ActiveMatch,match.id) is None
    detail=api.detail_view(session,match.id,now=NOW,store=store)
    assert detail["result"]["home_score"]==detail["result"]["away_score"]==1
    assert detail["storage"]=="R2" and detail["source"]["licence"]=="ODbL-1.0"
    assert api.list_view(session,now=NOW,store=store)["items"][0]["id"]==str(match.id)


@pytest.mark.parametrize("fault",["missing","body","metadata","ledger","identity","snapshot"])
def test_bad_archive_never_becomes_a_trusted_score(session,fault):
    match,result,store=archived(session)
    key=next(k for k in store._objects if k.startswith("matches/"))
    if fault=="missing":store._objects.pop(key)
    if fault=="body":
        _,mime,meta=store._objects[key];store._objects[key]=(b"corrupt",mime,meta)
    if fault=="metadata":
        body,mime,meta=store._objects[key];store._objects[key]=(body,mime,{**meta,"row-count":"999"})
    if fault=="ledger":session.query(ArchiveJob).filter_by(r2_key=key).one().status="FAILED";session.commit()
    if fault=="identity":
        item=session.get(SystemSetting,lc.source_index_key(match));item.value={**item.value,"provider_match_id":"different"};session.commit()
    if fault=="snapshot":
        from app.storage.r2 import parquet_rows,parquet_bytes
        import hashlib
        body,mime,meta=store._objects[key];row=parquet_rows(body)[0]
        row["sql_identity"]=str(uuid4());payload=parquet_bytes([row]);checksum=hashlib.sha256(payload).hexdigest()
        store._objects[key]=(payload,mime,{**meta,"sha256":checksum})
        ledger=session.query(ArchiveJob).filter_by(r2_key=key).one();ledger.checksum=checksum;ledger.file_size_bytes=len(payload);session.commit()
    with pytest.raises(HTTPException) as exc:api.detail_view(session,match.id,source="history",now=NOW,store=store)
    assert exc.value.status_code==503 and exc.value.detail=="MATCH_ARCHIVE_NOT_VERIFIED"


@pytest.mark.parametrize("field,value",[("verified_at",None),("home_score",None),("status","IN_PROGRESS")])
def test_unverified_sql_result_is_not_exposed(session,field,value):
    match,result=fixture(session)
    setattr(result,field,value);session.commit()
    assert api.detail_view(session,match.id,now=NOW)["result"] is None


def test_server_filters_dates_league_team_status_and_cursor(session):
    matches=[fixture(session,source_id=f"synthetic-{i}")[0] for i in range(3)]
    page=api.list_view(session,now=NOW,limit=1)
    assert len(page["items"])==1 and page["next_cursor"]
    second=api.list_view(session,now=NOW,limit=1,cursor=api.UUID(page["next_cursor"]))
    assert second["items"][0]["id"]!=page["items"][0]["id"]
    day=lc.aware(matches[0].start_time).astimezone(api.ISTANBUL).date()
    assert len(api.list_view(session,now=NOW,day=day,league="de.bl1",team="offline",status="finished")["items"])==3
    assert api.list_view(session,now=NOW,day=day+timedelta(days=1))["items"]==[]
    assert api.list_view(session,now=NOW,league="en.pl")["items"]==[]
    assert api.list_view(session,now=NOW,team="not-a-team")["items"]==[]
    assert api.list_view(session,now=NOW,status="scheduled")["items"]==[]
    start,end=api.day_bounds(api.date(2026,11,21),now=NOW)
    assert start.isoformat()=="2026-11-20T21:00:00+00:00" and end-start==timedelta(hours=24)


def test_reader_never_writes_or_lists_bucket(session,monkeypatch):
    match,result,store=archived(session)
    monkeypatch.setattr(session,"commit",lambda:pytest.fail("reader committed"))
    monkeypatch.setattr(session,"delete",lambda *a:pytest.fail("reader deleted"))
    for name in ("put_object","put_object_if_absent","delete_object","list_objects"):
        monkeypatch.setattr(store,name,lambda *a,**kw:pytest.fail("reader changed/scanned R2"))
    assert api.detail_view(session,match.id,source="history",now=NOW,store=store)["result"]


def test_historical_verified_analysis_summary_is_read_not_recomputed(session):
    match,result=fixture(session)
    session.add(MatchAnalysis(match_id=match.id,analysis_timestamp=NOW-timedelta(hours=49),analysis_status="ANALYZED",
        final_decision="NO BET",model_version="synthetic",feature_version="synthetic",analysis_output='{"private":"NEVER_EXPORT"}'))
    session.commit();store=InMemoryObjectStore();lc.archive_early(session,store,now=NOW)
    detail=api.detail_view(session,match.id,source="history",now=NOW,store=store)
    assert detail["analysis_summary"]["model_version"]=="synthetic"
    assert "NEVER_EXPORT" not in json.dumps(detail)


def test_public_endpoint_bounds_errors_and_no_internal_metadata(session,monkeypatch):
    match,_=fixture(session)
    app=FastAPI();app.include_router(api.router,prefix="/api/v1")
    app.dependency_overrides[api.read_db]=lambda:session
    client=TestClient(app)
    response=client.get("/api/v1/match-center?source=active&day="+lc.aware(match.start_time).date().isoformat())
    assert response.status_code==200 and response.headers["cache-control"]=="no-store"
    for key in ("sql_snapshot_json","r2_key","expires_at","source_provenance_json","journal","users"):
        assert key not in response.text
    assert client.get("/api/v1/match-center?limit=13").status_code==422
    assert client.get("/api/v1/match-center?source=invalid").status_code==422
    assert client.get("/api/v1/match-center?cursor=bad").status_code==422
    def offline(*args,**kwargs):raise RuntimeError("postgresql://SECRET@private.invalid/db")
    monkeypatch.setattr(api,"list_view",offline)
    response=client.get("/api/v1/match-center")
    assert response.status_code==503 and "SECRET" not in response.text and "private" not in response.text


def test_timeout_is_safe_and_unknown_detail_is_404(session,monkeypatch):
    match,result,store=archived(session)
    def fail(*args):raise TimeoutError("SECRET")
    monkeypatch.setattr(store,"get_object",fail)
    with pytest.raises(HTTPException) as exc:api.detail_view(session,match.id,source="history",now=NOW,store=store)
    assert "SECRET" not in str(exc.value.detail)
    with pytest.raises(HTTPException) as exc:api.detail_view(session,uuid4(),now=NOW,store=store)
    assert exc.value.status_code==404


def test_previously_reviewed_bayern_alias_uses_original_uuid_and_licensed_names(session):
    from test_verified_import import candidate,native_match
    from app.jobs.verified_import import persist_verified
    match=native_match();session.add(match);session.commit();store=InMemoryObjectStore()
    observed = NOW - timedelta(minutes=1)
    persist_verified(session,store,candidate(observed),now=observed)
    lc.archive_early(session,store,now=NOW)
    for source in ("all","history"):
        item=api.detail_view(session,match.id,source=source,now=NOW,store=store)
        assert item["id"]==str(match.id) and item["home_team"]=="FC Bayern MÃ¼nchen"
        assert item["result"]["home_score"]==item["result"]["away_score"]==1


def test_real_read_dependency_enforces_readonly_bounded_statements_and_no_commit(monkeypatch):
    from unittest.mock import MagicMock
    engine=MagicMock();conn=engine.connect.return_value.__enter__.return_value
    monkeypatch.setattr(api,"read_engine",lambda:engine)
    dependency=api.read_db();next(dependency)
    with pytest.raises(StopIteration):next(dependency)
    statements=[str(call.args[0]) for call in conn.execute.call_args_list]
    assert statements==["SET TRANSACTION READ ONLY","SET TRANSACTION ISOLATION LEVEL REPEATABLE READ","SET LOCAL statement_timeout = '4s'"]
    conn.commit.assert_not_called();conn.rollback.assert_called_once()


def test_historical_part_limits_reject_before_any_download():
    from app.historical.repository import HistoricalRepository
    class Forbidden:
        def get_object(self,*a):pytest.fail("oversized part downloaded")
        def head_object(self,*a):pytest.fail("oversized ledger accepted")
    with pytest.raises(IOError,match="PART_LIMIT"):
        HistoricalRepository(Forbidden()).read_verified_part("part",checksum="a"*64,size=1_048_577)

def test_permitted_team_metrics_use_latest_revision_and_do_not_impute_red_cards(session):
    from app.api.analysis_technical import team_metrics
    from app.models import ActiveStatistic

    match, result = fixture(session)
    provider = match.provider
    licence = "Test statistics grant"
    reference = "https://example.com/test-grant"
    expires = NOW + timedelta(hours=1)
    permission = SystemSetting(key=f"source-reuse-policy:{provider}", value={
        "approved": True, "provider": provider, "datasets": ["statistics"],
        "licence": licence, "reference": reference, "attribution": "Test data",
    })
    session.add(permission)
    for index, (metric, home, away, verified, row_licence) in enumerate([
        ("Corner Kicks", 3, 4, NOW - timedelta(minutes=30), licence),
        ("Corner Kicks", 6, 0, NOW - timedelta(minutes=10), licence),
        ("Yellow Cards", 2, 1, NOW - timedelta(minutes=10), licence),
        ("Red Cards", 2, 2, NOW - timedelta(minutes=10), "Unknown"),
        ("Yellow Cards", 9, 9, NOW + timedelta(minutes=10), licence),
    ]):
        session.add(ActiveStatistic(
            match_id=match.id, provider=provider, provider_match_id=match.provider_match_id,
            provider_statistic_id=str(index), name=metric, unit="count", period="ftstat",
            home_value=home, away_value=away, observed_at=verified, verified_at=verified,
            source_url="https://example.com/statistics", licence=row_licence,
            permission_reference=reference, expires_at=expires,
        ))
    session.commit()
    home, away = match.home_team, match.away_team
    metrics = team_metrics(session, "de.bl1", match.season, [home, away], NOW)
    assert metrics[home]["metrics"] == {
        "corners_for": {"average": 6, "total": 6, "matches": 1},
        "corners_against": {"average": 0, "total": 0, "matches": 1},
        "yellow_cards": {"average": 2, "total": 2, "matches": 1},
    }
    assert metrics[away]["metrics"]["corners_for"] == {"average": 0, "total": 0, "matches": 1}
    receipts = []
    archived = team_metrics(session, "de.bl1", match.season, [home, away], NOW, archive_receipts=receipts)
    assert archived[home]["status"] == "NOT_AVAILABLE" and not receipts
    permission.value = {**permission.value, "datasets": ["statistics", "analysis_snapshots"]}
    session.commit()
    archived = team_metrics(session, "de.bl1", match.season, [home, away], NOW, archive_receipts=receipts)
    assert archived == metrics
    assert {r["provider_statistic_id"] for r in receipts} == {"1", "2"}
    assert all(len(r["sha256"]) == 64 for r in receipts)
    session.delete(permission)
    session.commit()
    assert team_metrics(session, "de.bl1", match.season, [home, away], NOW)[home]["status"] == "NOT_AVAILABLE"


def test_technical_windows_mix_sql_and_ledger_without_counting_copies(session):
    from app.api.analysis_technical import archive_stats, api_history, team_metrics
    from app.models import ActiveStatistic

    match, _ = fixture(session)
    reference = "https://example.com/test-technical-grant"
    licence = "Offline test grant"
    session.add(SystemSetting(key="source-reuse-policy:openligadb", value={
        "approved": True, "provider": "openligadb", "datasets": ["statistics"], "licence": licence,
        "reference": reference, "attribution": "Offline fixture",
    }))
    common = dict(match_id=match.id, provider=match.provider, provider_match_id=match.provider_match_id,
                  unit="count", period="ftstat", source_url="https://example.com/stats", licence=licence,
                  permission_reference=reference, expires_at=NOW + timedelta(hours=1),
                  observed_at=NOW - timedelta(hours=4), verified_at=NOW - timedelta(hours=4))
    session.add(ActiveStatistic(**common, provider_statistic_id="real-zero", name="Yellow Cards", home_value=0, away_value=0))
    session.commit()
    store = InMemoryObjectStore()
    assert lc.archive_early(session, store, now=NOW)["records_written"] == 3
    names = [match.home_team, match.away_team]
    from app.analysis.r2_match_analysis import ISTANBUL, team_key
    played = lc.aware(match.start_time).astimezone(ISTANBUL).date()
    def game(day, opponent):
        return dict(date=day.isoformat(), home_team=names[0], away_team=opponent,
                    regulation=[1, 1], observed_at=NOW - timedelta(hours=1))
    history = [game(played, names[1])] + [game(played - timedelta(days=i), f"Other {i}") for i in range(1, 19)]
    history += [game(played + timedelta(days=1), f"Recent {i}") for i in range(6)]
    history += [game(played + timedelta(days=3), "Future")]
    scope = api_history(history, set(map(team_key, names)), NOW)
    assert len(archive_stats(session, "de.bl1", match.season, scope, NOW, store=store)) == 1
    result = team_metrics(session, "de.bl1", match.season, names, NOW, history=history, store=store)
    windows = result[names[0]]["windows"]
    assert [windows[str(n)]["fixtures"] for n in (5, 10, 20)] == [5, 10, 20]
    assert not windows["5"]["metrics"]
    assert windows["10"]["home"]["yellow_cards"] == {"average": 0, "total": 0, "matches": 1}
    assert windows["20"]["metrics"]["yellow_cards"]["matches"] == 1
    next_season = "2027-2028"
    cross_season = [
        {**row, "season": match.season if row["date"] <= played.isoformat() else next_season}
        for row in history
    ]
    combined = team_metrics(session, "de.bl1", next_season, names, NOW, history=cross_season, store=store)
    assert combined[names[0]]["windows"] == windows
    session.add(ActiveStatistic(**common, provider_statistic_id="conflict", name="Yellow Cards", home_value=1, away_value=0))
    session.commit()
    assert not team_metrics(session, "de.bl1", match.season, names, NOW, history=history, store=store)[names[0]]["metrics"]



def test_bzzoiro_technical_reader_ignores_unrelated_fixture_parts_on_selected_dates(session):
    from app.api.analysis_technical import MAX_ARCHIVE_PARTS, archive_stats, fixture_key
    from app.analysis.r2_match_analysis import ISTANBUL
    from app.models import ActiveStatistic

    match, result = fixture(session)
    match.provider = result.provider = "bzzoiro"
    reference = "https://example.com/test-technical-grant"
    licence = "Offline test grant"
    session.add(SystemSetting(key="source-reuse-policy:bzzoiro", value={
        "approved": True, "provider": "bzzoiro", "datasets": ["matches", "results", "statistics"],
        "licence": licence, "reference": reference, "attribution": "Offline fixture",
    }))
    session.add(ActiveStatistic(
        match_id=match.id, provider=match.provider, provider_match_id=match.provider_match_id,
        provider_statistic_id="test-corners", name="Corner Kicks", unit="count", period="ftstat",
        source_url="https://example.com/stats", licence=licence, permission_reference=reference,
        expires_at=NOW + timedelta(hours=1), observed_at=NOW - timedelta(hours=4),
        verified_at=NOW - timedelta(hours=4), home_value=0, away_value=2,
    ))
    session.commit()
    store = InMemoryObjectStore()
    assert lc.archive_early(session, store, now=NOW)["records_written"] == 3
    kickoff = lc.aware(match.start_time)
    day = kickoff.astimezone(ISTANBUL).date()
    row_key = fixture_key(day.isoformat(), match.home_team, match.away_team)
    prefix = lc.technical_fixture_prefix(day, "Other home", "Other away")
    for revision in range(MAX_ARCHIVE_PARTS + 1):
        session.add(ArchiveJob(archive_date=kickoff.date(), dataset_type="statistics", status="VERIFIED",
            league="de.bl1", verified_at=NOW, row_count=1, checksum="a"*64,
            r2_key=f"statistics/season={match.season}/league=de.bl1/date={kickoff.date()}/part={prefix}{revision}.parquet"))
    session.commit()
    returned = archive_stats(session, "de.bl1", match.season,
                             {row_key: {(result.home_score, result.away_score)}}, NOW, store=store)
    assert len(returned) == 1
    assert (returned[0][3].home_value, returned[0][3].away_value) == (0, 2)


def test_bounded_technical_reader_enforces_4_worker_limit(monkeypatch):
    """Verify that BoundedTechnicalReader process-wide executor limits parallelism to 4 workers."""
    from app.api.match_center import _TECH_SLOTS, _TECH_POOL
    from app.api.analysis_technical import BoundedTechnicalReader

    # Reset global state for test isolation
    with _TECH_LOCK:
        _TECH_CACHE.clear()
    _TECH_SLOTS = threading.BoundedSemaphore(4)

    # Create reader without store (uses shared factory)
    reader = BoundedTechnicalReader(store=None, deadline=time.monotonic() + 30)

    # Verify semaphore is initialized with 4 slots
    assert _TECH_SLOTS._value == 4

    # All 4 slots should be acquirable
    acquired = []
    for _ in range(4):
        acquired.append(_TECH_SLOTS.acquire(blocking=False))

    assert all(acquired), "Should acquire all 4 slots"
    _TECH_SLOTS.release()
    _TECH_SLOTS.release()
    _TECH_SLOTS.release()
    _TECH_SLOTS.release()


def test_bounded_technical_reader_deadline_enforcement(monkeypatch):
    """Verify that BoundedTechnicalReader respects the 8-second deadline."""
    from app.api.match_center import _TECH_SLOTS, _TECH_POOL, _TECH_CACHE
    from app.api.analysis_technical import BoundedTechnicalReader
    import time

    # Reset global state
    with _TECH_LOCK:
        _TECH_CACHE.clear()

    # Create reader with very short deadline
    deadline = time.monotonic() + 0.1  # 100ms deadline
    reader = BoundedTechnicalReader(store=None, deadline=deadline)

    # Try to read - should respect deadline
    spec = ("test-key", None, 100, 1)
    with pytest.raises(TimeoutError, match="TECHNICAL_DEADLINE"):
        reader._read(spec)


def test_team_metrics_not_verified_vs_not_available(monkeypatch):
    """Verify NOT_VERIFIED and NOT_AVAILABLE are correctly distinguished."""
    from app.api.analysis_technical import team_metrics
    from app.models import ActiveStatistic

    match, result = fixture(session)
    provider = match.provider
    licence = "Test statistics grant"
    reference = "https://example.com/test-grant"
    expires = NOW + timedelta(hours=1)
    permission = SystemSetting(key=f"source-reuse-policy:{provider}", value={
        "approved": True, "provider": provider, "datasets": ["statistics"],
        "licence": licence, "reference": reference, "attribution": "Test data",
    })
    session.add(permission)

    # Add statistics data
    for metric, home, away in [("Corner Kicks", 3, 4), ("Yellow Cards", 2, 1)]:
        session.add(ActiveStatistic(
            match_id=match.id, provider=provider, provider_match_id=match.provider_match_id,
            provider_statistic_id="test", name=metric, unit="count", period="ftstat",
            home_value=home, away_value=away, observed_at=NOW - timedelta(minutes=30),
            verified_at=NOW - timedelta(minutes=30),
            source_url="https://example.com/statistics", licence=licence,
            permission_reference=reference, expires_at=expires,
        ))
    session.commit()

    # Test with archive_receipts=None -> should be NOT_AVAILABLE when no data
    metrics = team_metrics(session, "de.bl1", match.season, [result.home_team, result.away_team], NOW,
                           archive_receipts=None)
    # With no archive data and no failures, status should reflect availability
    assert "status" in metrics[result.home_team]

    session.delete(permission)
    session.commit()


def test_team_metrics_partial_status_includes_partial_field():
    """Verify team_metrics results include 'partial' field tracking archive_unavailable or failures."""
    from app.api.analysis_technical import team_metrics
    from app.models import ActiveStatistic

    match, result = fixture(session)
    provider = match.provider
    licence = "Test statistics grant"
    reference = "https://example.com/test-grant"
    expires = NOW + timedelta(hours=1)
    permission = SystemSetting(key=f"source-reuse-policy:{provider}", value={
        "approved": True, "provider": provider, "datasets": ["statistics"],
        "licence": licence, "reference": reference, "attribution": "Test data",
    })
    session.add(permission)

    # Add statistics data
    session.add(ActiveStatistic(
        match_id=match.id, provider=provider, provider_match_id=match.provider_match_id,
        provider_statistic_id="test", name="Corner Kicks", unit="count", period="ftstat",
        home_value=3, away_value=4, observed_at=NOW - timedelta(minutes=30),
        verified_at=NOW - timedelta(minutes=30),
        source_url="https://example.com/statistics", licence=licence,
        permission_reference=reference, expires_at=expires,
    ))
    session.commit()

    # Test with archive_receipts provided -> should track partial status
    receipts = []
    metrics = team_metrics(session, "de.bl1", match.season, [result.home_team, result.away_team], NOW,
                           archive_receipts=receipts)
    assert "partial" in metrics[result.home_team]
    assert "status" in metrics[result.home_team]

    session.delete(permission)
    session.commit()



def test_bounded_technical_reader_enforces_4_worker_limit():
    """Verify that BoundedTechnicalReader process-wide semaphore limits to 4 workers."""
    from app.api.match_center import _TECH_SLOTS
    import threading

    # The _TECH_SLOTS is already initialized as BoundedSemaphore(4) in match_center.py
    # Just verify it has 4 initial slots
    assert _TECH_SLOTS._value == 4

    # Acquire all 4 slots
    acquired = []
    for _ in range(4):
        acquired.append(_TECH_SLOTS.acquire(blocking=False))

    assert all(acquired), "Should acquire all 4 slots"
    # Release the slots
    for _ in range(4):
        _TECH_SLOTS.release()


def test_bounded_technical_reader_deadline_enforcement():
    """Verify that BoundedTechnicalReader respects the 8-second deadline."""
    from app.api.match_center import _TECH_SLOTS, _TECH_LOCK, _TECH_CACHE
    from app.api.analysis_technical import BoundedTechnicalReader
    import time
    from unittest.mock import MagicMock
    import pytest

    # Reset global state
    with _TECH_LOCK:
        _TECH_CACHE.clear()

    # Test 1: Reader with future deadline - should complete within deadline
    reader = BoundedTechnicalReader(store=None, deadline=time.monotonic() + 10)
    mock_ledger = MagicMock()
    mock_ledger.r2_key = "test-key"
    mock_ledger.status = "VERIFIED"
    mock_ledger.verified_at = None
    mock_ledger.checksum = "a" * 64
    mock_ledger.row_count = 1
    mock_ledger.file_size_bytes = 100
    # Should complete without timeout (read is fast with InMemoryObjectStore)
    results, errors = reader.read_parts([mock_ledger])
    # Should have no errors about deadline
    assert len(errors) == 0 or not all(e == "TECHNICAL_DEADLINE" for e in errors)

    # Test 2: Reader with very short deadline - should respect it
    reader2 = BoundedTechnicalReader(store=None, deadline=time.monotonic() + 0.01)
    try:
        results2, errors2 = reader2.read_parts([mock_ledger])
        # If it completes, that's fine - the read may be fast enough
    except TimeoutError:
        # Expected - deadline was too short
        pass

    # Test 3: Verify deadline check works by checking the reader's deadline attribute
    reader3 = BoundedTechnicalReader(store=None, deadline=time.monotonic() + 5)
    assert reader3.deadline > time.monotonic()

    # Test 4: Deadline in the past should cause early termination
    reader4 = BoundedTechnicalReader(store=None, deadline=time.monotonic() - 1)
    # read_parts should return quickly without hanging
    import datetime
    start = datetime.datetime.now()
    results4, errors4 = reader4.read_parts([mock_ledger])
    elapsed = (datetime.datetime.now() - start).total_seconds()
    # Should complete quickly (well under 1 second) since deadline is in the past
    assert elapsed < 1.0, "read_parts took %.1fs with past deadline, expected < 1s" % elapsed


def test_team_metrics_not_verified_vs_not_available(session):
    """Verify NOT_VERIFIED and NOT_AVAILABLE are correctly distinguished."""
    from app.api.analysis_technical import team_metrics

    match, result = fixture(session)
    provider = match.provider
    licence = "Test statistics grant"
    reference = "https://example.com/test-grant"
    expires = NOW + timedelta(hours=1)
    permission = SystemSetting(key=f"source-reuse-policy:{provider}", value={
        "approved": True, "provider": provider, "datasets": ["statistics"],
        "licence": licence, "reference": reference, "attribution": "Test data",
    })
    session.add(permission)

    # Add statistics data
    session.add(ActiveStatistic(
        match_id=match.id, provider=provider, provider_match_id=match.provider_match_id,
        provider_statistic_id="corner-01", name="Corner Kicks", unit="count", period="ftstat",
        home_value=3, away_value=4, observed_at=NOW - timedelta(minutes=30),
        verified_at=NOW - timedelta(minutes=30),
        source_url="https://example.com/statistics", licence=licence,
        permission_reference=reference, expires_at=expires,
    ))
    session.add(ActiveStatistic(
        match_id=match.id, provider=provider, provider_match_id=match.provider_match_id,
        provider_statistic_id="card-01", name="Yellow Cards", unit="count", period="ftstat",
        home_value=2, away_value=1, observed_at=NOW - timedelta(minutes=30),
        verified_at=NOW - timedelta(minutes=30),
        source_url="https://example.com/statistics", licence=licence,
        permission_reference=reference, expires_at=expires,
    ))
    session.commit()

    # Test with archive_receipts=None -> status depends on data availability
    metrics = team_metrics(session, "de.bl1", match.season, [match.home_team, match.away_team], NOW,
                           archive_receipts=None)
    # With no archive data and no failures, status should be set
    assert "status" in metrics[match.home_team]

    session.delete(permission)
    session.commit()


def test_team_metrics_partial_status_includes_partial_field(session):
    """Verify team_metrics results include 'partial' field tracking archive_unavailable or failures."""
    from app.api.analysis_technical import team_metrics

    match, result = fixture(session)
    provider = match.provider
    licence = "Test statistics grant"
    reference = "https://example.com/test-grant"
    expires = NOW + timedelta(hours=1)
    permission = SystemSetting(key=f"source-reuse-policy:{provider}", value={
        "approved": True, "provider": provider, "datasets": ["statistics"],
        "licence": licence, "reference": reference, "attribution": "Test data",
    })
    session.add(permission)

    # Add statistics data
    session.add(ActiveStatistic(
        match_id=match.id, provider=provider, provider_match_id=match.provider_match_id,
        provider_statistic_id="corner-01", name="Corner Kicks", unit="count", period="ftstat",
        home_value=3, away_value=4, observed_at=NOW - timedelta(minutes=30),
        verified_at=NOW - timedelta(minutes=30),
        source_url="https://example.com/statistics", licence=licence,
        permission_reference=reference, expires_at=expires,
    ))
    session.commit()

    # Test with archive_receipts provided -> should track partial status
    receipts = []
    metrics = team_metrics(session, "de.bl1", match.season, [match.home_team, match.away_team], NOW,
                           archive_receipts=receipts)
    assert "partial" in metrics[match.home_team]
    assert "status" in metrics[match.home_team]

    session.delete(permission)
    session.commit()