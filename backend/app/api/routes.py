from datetime import datetime, timedelta, timezone
from os import getenv
from functools import lru_cache
from app.archive.versioned_archive import Archive
from app.api import public_views
from zoneinfo import ZoneInfo
from typing import Any
from uuid import UUID

from app.analysis.groq import groq_health
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.api.connections import schema_report, r2_check
from app.archive.bzzoiro_reader import read_r2_bzzoiro_archive
from app.archive.team_identity import resolve_verified_team_id
from app.analysis.h2h import h2h_history
from app.db.session import engine, get_db
from app.analysis.odds import project_odds_snapshots
from app.analysis.scanning import (_r2_history, _run_analysis, _statistics_for_match, _verified_history, scan_upcoming_matches)
from app.analysis.engine import (SimilarityThresholds, form_analyzer, goals_analyzer,
    historical_similarity, h2h_analyzer, no_bet_reasons, scan_matches)
from app.analysis.ai import create_ai_provider
from app.analysis.pipeline import analyze_match
from app.analysis.persistence import persist_paper_prediction, record_analysis
from app.historical.repository import HistoricalRepository
from app.models import ActiveMatch, ActiveOdds, ArchiveJob, Bookmaker, Coupon, CouponItem, DailyMetric, JobRun, Lesson, MatchAnalysis, MatchResult, Prediction
from app.providers.base import ProviderFailure
from app.providers.registry import ProviderCaller, create_provider, provider_health
from app.storage.r2 import R2NotConfigured, R2ObjectStore
from app.storage.monitor import StorageMonitor

router = APIRouter()


def _serialize(model) -> dict:
    return {column.name: getattr(model, column.name) for column in model.__table__.columns}


def _component_status(configured: bool, connected: bool | None = None, *, error: bool = False) -> str:
    if not configured:
        return "NOT_CONFIGURED"
    if error:
        return "ERROR"
    if connected is None:
        return "CONFIGURED"
    return "CONNECTED" if connected else "UNAVAILABLE"


def health() -> dict[str, Any]:
    settings = get_settings()
    database = ("NOT_CONFIGURED" if settings.database_url_missing else
                "ERROR" if not settings.database_url_valid else "UNAVAILABLE")
    r2_only = getenv("MA_ANALIZ_STORAGE_MODE") == "r2_only"
    database_schema = "NOT_VERIFIED"
    worker, archive = "UNKNOWN", "NO_VERIFIED_ARCHIVES"
    if r2_only:
        database, database_schema, archive = "DISABLED_R2_ONLY", "NOT_REQUIRED", "NOT_VERIFIED"
    if not r2_only and engine is not None and settings.database_url_valid:
        try:
            with engine.connect() as connection:
                connection.execute(text("SET TRANSACTION READ ONLY"))
                connection.execute(text("SET LOCAL statement_timeout = '5s'"))
                connection.execute(text("SELECT 1"))
                database = "CONNECTED"
                database_schema = schema_report(connection)["schema"]
                latest_job = connection.execute(select(JobRun.status).order_by(JobRun.started_at.desc()).limit(1)).scalar_one_or_none()
                latest_archive = connection.execute(select(ArchiveJob.status).order_by(ArchiveJob.created_at.desc()).limit(1)).scalar_one_or_none()
            database = "CONNECTED"
            worker = latest_job or "NO_JOB_RUNS"
            archive = latest_archive or "NO_ARCHIVES"
        except Exception:
            # A missing table must not overwrite a successful SELECT 1.
            if database != "CONNECTED":
                database = "UNAVAILABLE"
            worker = "UNKNOWN"
            archive = "UNKNOWN"
    provider_info = provider_health()
    provider_connected = provider_info.get("status") == "PROVIDER_OK"
    provider_configured = provider_info.get("status") != "PROVIDER_NOT_CONFIGURED"
    provider_component = _component_status(provider_configured, provider_connected,
                                           error=provider_info.get("status") == "PROVIDER_ERROR")

    selected_provider = (settings.provider_id or "").lower()
    goaloo_configured = selected_provider == "goaloo" and bool(settings.enabled_league_ids)
    sportmonks_configured = selected_provider == "sportmonks" and bool(settings.provider_api_token)
    goaloo_status = (provider_component if goaloo_configured and selected_provider == "goaloo"
                     else _component_status(goaloo_configured))
    sportmonks_status = provider_component if selected_provider == "sportmonks" else _component_status(sportmonks_configured)

    # Public response exposes only an allowlisted status, never diagnostic details.
    preloaded = r2_only and getenv("MA_ANALIZ_PRELOAD_R2") == "1"
    if preloaded:
        from app.storage.v6610 import batch
        snapshot = batch()
        archive = "VERIFIED_AT_STARTUP"
        r2_status = "VERIFIED_SNAPSHOT"
        current = datetime.now(ZoneInfo("Europe/Istanbul")).date().isoformat() in snapshot["days"]
    else:
        r2_status = {"ACCESSIBLE": "CONNECTED", "NOT_CONFIGURED": "NOT_CONFIGURED",
                     "INVALID_CONFIGURATION": "ERROR"}.get(r2_check(settings)["status"], "UNAVAILABLE")

    groq_status, groq_reason = groq_health(settings)

    telegram_configured = bool(settings.telegram_bot_token and settings.telegram_chat_id)
    return {
        "status": "ok" if ((preloaded and current) or
                           (not r2_only and database == "CONNECTED" and database_schema == "READY")) else "degraded",
        "storage_mode": "R2_ONLY" if r2_only else "LEGACY",
        "storage_readiness": ("VERIFIED_SNAPSHOT" if preloaded and current else "PARTIAL") if r2_only else database_schema,
        "provider": provider_info["status"],
        "provider_status": provider_component,
        "provider_health": provider_info,
        "odds_provider": provider_info["status"],
        "database": database,
        "database_schema": database_schema,
        "r2": r2_status,
        "worker": worker,
        "archive": archive,
        "telegram": _component_status(telegram_configured),
        "ai": groq_status if (settings.ai_provider or "").lower() == "groq" else
              _component_status(bool(settings.ai_provider and settings.ai_api_key)),
        "groq_health": {"status": groq_status, "reason": groq_reason,
                        "model": settings.groq_model if groq_status == "CONNECTED" else None},
        "services": {"goaloo": goaloo_status, "sportmonks": sportmonks_status,
                     "r2": r2_status, "postgres": database, "groq": groq_status,
                     "telegram": _component_status(telegram_configured),
                     "scanner": "NOT_CONFIGURED" if not provider_configured else "CONFIGURED",
                     "historical_data": archive if preloaded else "NOT_VERIFIED" if r2_only else ("CONNECTED" if r2_status == "CONNECTED" else r2_status),
                     "provider": provider_component,
                     "odds": "CONNECTED" if provider_connected else provider_component,
                     "ai": groq_status},
    }


@router.get("/health")
def health_endpoint() -> dict[str, Any]:
    return health()


@router.get("/system/status")
def system_status() -> dict:
    readiness = health()
    return {
        "status": readiness["status"],
        "provider_mode": readiness["provider"],
        "storage_mode": readiness["storage_mode"],
        "storage_readiness": readiness["storage_readiness"],
        "services": {**readiness["services"],
                     "odds_provider": readiness["provider_status"],
                     "database": readiness["database"], "worker": readiness["worker"],
                     "archive": readiness["archive"]},
    }


@router.get("/storage")
@router.get("/system/storage")
def storage() -> dict:
    result = StorageMonitor(engine).snapshot()
    result["r2"]["daily_growth_bytes"] = None
    if engine is not None:
        try:
            with engine.connect() as connection:
                metrics = connection.execute(
                    select(DailyMetric.date, DailyMetric.r2_bytes)
                    .where(DailyMetric.r2_bytes.is_not(None))
                    .order_by(DailyMetric.date.desc()).limit(2)
                ).all()
                if len(metrics) == 2:
                    result["r2"]["daily_growth_bytes"] = int(metrics[0].r2_bytes) - int(metrics[1].r2_bytes)
        except Exception:
            pass
    return result


def _league_fixture_status(league_id: str, season: str) -> dict:
    """Read-only fixture status for one league; no DB/R2 write."""
    return {
        "league_id": league_id,
        "season": season,
        "source": "openligadb" if league_id == "de.bl1" else "openfootball",
        "sql_ingest": "NOT_VERIFIED",
        "independent_final": "NOT_VERIFIED",
        "r2_archived": "NOT_VERIFIED",
        "source_license": ("ODbL-1.0" if league_id == "de.bl1"
                           else "BLOCKED_SOURCE_LICENSE" if league_id == "tr.1"
                           else "NOT_VERIFIED"),
        "odds_blocked": league_id == "de.bl1",
    }


@router.get("/archive/r2/fixture-status")
def fixture_status() -> dict:
    """Read-only fixture status across reviewed leagues. No production write."""
    leagues = [
        _league_fixture_status("de.bl1", "2026-2027"),
        _league_fixture_status("en.pl", "2026-2027"),
        _league_fixture_status("es.1", "2026-2027"),
        _league_fixture_status("it.1", "2026-2027"),
        _league_fixture_status("fr.1", "2026-2027"),
        _league_fixture_status("be.1", "2026-2027"),
        _league_fixture_status("tr.1", "2026-2027"),
    ]
    return {
        "status": "OK",
        "leagues": leagues,
        "count": len(leagues),
        "odds_blocked_note": "Goaloo /ajax/ odds endpoint remains robots-blocked (BLOCKED)",
    }


_BZZO_SEASONS = ("2024-2025", "2025-2026", "2026-2027")
_DOMESTIC_LEAGUES = ("de.bl1", "en.pl", "es.1", "it.1", "fr.1", "be.1", "tr.1")
_EUROPEAN_CUP_LEAGUES = ("uefa.cl", "uefa.el", "uefa.ecl")


class _R2ReadOnlyStore:
    """Thin read-only R2 store for archive reads. No writes, local bucket only."""
    def __init__(self) -> None:
        from app.core.config import get_settings
        import boto3
        from botocore.config import Config
        cfg = get_settings()
        self._bucket = "sdfgdsgdg"  # Production read-only bucket
        self._client = boto3.client(
            "s3",
            endpoint_url=cfg.r2_endpoint,
            aws_access_key_id=cfg.r2_access_key_id,
            aws_secret_access_key=cfg.r2_secret_access_key,
            region_name=cfg.r2_region,
            config=Config(retries={"max_attempts": 2}, connect_timeout=5, read_timeout=10),
        )

    def get_object(self, key: str) -> bytes:
        resp = self._client.get_object(Bucket=self._bucket, Key=key)
        with resp["Body"] as stream:
            if resp["ContentLength"] > 16777216:
                raise ValueError("ARCHIVE_SIZE")
            return stream.read(16777217)


_R2_STORE: _R2ReadOnlyStore | None = None


def _get_r2_store() -> _R2ReadOnlyStore:
    global _R2_STORE
    if _R2_STORE is None:
        _R2_STORE = _R2ReadOnlyStore()
    return _R2_STORE





@lru_cache(maxsize=1)
def _archive(pin):
    return Archive(_get_r2_store().get_object, pin)


@lru_cache(maxsize=6)
def _load_league_rows(league: str):
    from app.archive.bzzoiro_reader import read_r2_bzzoiro_archive
    rows = []
    if league in _DOMESTIC_LEAGUES:
        for season in _BZZO_SEASONS:
            if league == "tr.1" and season == "2026-2027":
                continue
            result = read_r2_bzzoiro_archive(_get_r2_store(), league, season)
            rows.extend(result.rows)
    return rows


@router.get("/h2h")
def h2h_endpoint(
    home_team: str = Query(..., min_length=1),
    away_team: str = Query(..., min_length=1),
    league: str = Query(..., min_length=1),
    match_id: str | None = Query(None),
    as_of: str | None = Query(None),
    window: int | None = Query(None),
    venue: str | None = Query(None),
    competition: str | None = Query(None),
    season: str | None = Query(None),
    date_from: str | None = Query(None),
    date_to: str | None = Query(None),
) -> dict:
    """Read-only head-to-head history between two verified teams before ``as_of``.

    Teams are matched by verified provider_team_id (never fuzzy names). Missing
    technical fields keep their real sample count - never zero-filled.
    ``window`` is only sent when a concrete window (5/10/20) is requested;
    ``venue`` is only sent when a concrete venue filter is active.
    """
    from datetime import datetime, timezone

    if (league not in _DOMESTIC_LEAGUES + _EUROPEAN_CUP_LEAGUES or
            window not in (None, 5, 10, 20) or venue not in (None, "home", "away") or
            any(len(v or "") > 128 for v in (home_team,away_team,match_id,as_of,season,competition,date_from,date_to))):
        raise HTTPException(422, detail="INVALID_H2H_FILTER")
    now = datetime.now(timezone.utc)
    try:
        as_of_dt = datetime.fromisoformat(as_of.replace("Z", "+00:00")) if as_of else now
        if not as_of_dt.tzinfo:
            raise ValueError()
        for date_filter in (date_from, date_to):
            if date_filter:
                datetime.strptime(date_filter, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(400, detail="INVALID_AS_OF")
    home_id = resolve_verified_team_id(league, home_team)
    away_id = resolve_verified_team_id(league, away_team)
    if public_views.enabled():
        from app.api.local_archive import visible_archive_match
        from app.jobs.v6610_daily import web_state
        fixture = next((m for day, group in web_state()["days"].items() if public_views.in_week(day)
                        for m in group if m["id"] == match_id and m["date"] == day and not m.get("schedule_conflict")), None)
        if not fixture and league in _EUROPEAN_CUP_LEAGUES and as_of:
            from app.api.cup_fixture_display import approved, extend_report
            day = as_of_dt.astimezone(public_views.IST).date()
            if public_views.in_week(day.isoformat()):
                from app.api.daily_prediction import nearby_fixtures
                report = extend_report(nearby_fixtures(day, now), day, now, only=league)
                fixture = next((m for m in report["matches"] if m["id"] == match_id and approved(m)), None)
        if fixture:
            kickoff = datetime.fromisoformat(fixture["kickoff_time"])
            native = fixture["source_match_id"]
            competition_key = fixture["league_id"]
        else:
            fixture = visible_archive_match(match_id)
            kickoff = fixture["kickoff_utc"]
            native = fixture["provider_match_id"]
            competition_key = fixture["league"]
        if (not as_of or as_of_dt != kickoff or
                (competition_key, fixture["home_team"], fixture["away_team"]) != (league,home_team,away_team)):
            raise HTTPException(422, detail="H2H_IDENTITY")
        home_id, away_id = (fixture.get(s+"_provider_team_id") for s in ("home","away"))
        match_id = str(native)
    elif match_id and getenv("MA_ANALIZ_V6610") == "1":
        from app.jobs.v6610_daily import web_state
        fixture = next((m for day in web_state()["days"].values() for m in day if m["id"] == match_id), None)
        if not fixture or (fixture["league_id"], fixture["home_team"], fixture["away_team"]) != (league,home_team,away_team):
            raise HTTPException(422, detail="H2H_IDENTITY")
        home_id, away_id = (fixture.get(s+"_provider_team_id") for s in ("home","away"))
        as_of_dt = min(as_of_dt, datetime.fromisoformat(fixture["kickoff_time"]))
        match_id = str(fixture["source_match_id"])
    as_of_dt = min(as_of_dt, now)
    pin = getenv("MA_ANALIZ_V72_MANIFEST_SHA")
    try:
        rows = [] if not home_id or not away_id or home_id == away_id else (
            list(_archive(pin).history(home_id, away_id, season, competition)) if pin else _load_league_rows(league))
    except Exception as exc:
        raise HTTPException(503, detail="H2H_ARCHIVE_UNAVAILABLE") from exc
    return h2h_history(
        home_team, away_team, home_id, away_id, rows,
        league=league, as_of=as_of_dt,
        window=window if window in (5, 10, 20) else None,
        venue=venue if venue in ("home", "away") else None,
        competition=competition, season=season,
        date_from=date_from, date_to=date_to,
        exclude_match_id=match_id,
    )


@router.get("/match-center/pipeline-status")
def pipeline_status() -> dict:
    """Read-only daily data chain status. No production write."""
    stages = [
        {"name": "Fixture Sync", "status": "NOT_VERIFIED", "source": "OpenLigaDB / OpenFootball"},
        {"name": "PostgreSQL Ingest", "status": "NOT_VERIFIED", "source": "PostgreSQL"},
        {"name": "Independent FINAL", "status": "NOT_VERIFIED", "source": "OpenLigaDB + Football-Data"},
        {"name": "R2 Verified Archive", "status": "NOT_VERIFIED", "source": "R2"},
        {"name": "History API", "status": "NOT_VERIFIED", "source": "Match Center"},
        {"name": "Match Analysis", "status": "NOT_VERIFIED", "source": "Analysis Engine"},
    ]
    all_pass = all(s["status"] == "PASS" for s in stages)
    any_blocked = any(s["status"] == "BLOCKED" for s in stages)
    overall = "PASS" if all_pass else ("BLOCKED" if any_blocked else "NOT_VERIFIED")
    return {
        "status": overall,
        "stages": stages,
        "dry_run_default": True,
        "auto_delete_enabled": False,
        "odds_blocked": True,
    }


@router.get("/matches")
def list_matches(db: Session = Depends(get_db), limit: int = 100) -> list[dict]:
    now = datetime.now(timezone.utc)
    rows = db.scalars(select(ActiveMatch).where(ActiveMatch.expires_at > now).order_by(ActiveMatch.start_time).limit(max(1, min(limit, 500)))).all()
    ids = [row.id for row in rows]
    results = {row.match_id: row for row in db.scalars(select(MatchResult).where(
        MatchResult.match_id.in_(ids),
        (MatchResult.verified_at.is_(None) | (MatchResult.verified_at <= now)),
    )).all()} if ids else {}
    ranked = select(MatchAnalysis.id.label("id"), func.row_number().over(
        partition_by=MatchAnalysis.match_id,
        order_by=(MatchAnalysis.analysis_timestamp.desc(), MatchAnalysis.id.desc()),
    ).label("position")).where(MatchAnalysis.match_id.in_(ids),
        MatchAnalysis.analysis_timestamp <= now).subquery()
    analyses = {row.match_id: row for row in db.scalars(select(MatchAnalysis).join(
        ranked, ranked.c.id == MatchAnalysis.id).where(ranked.c.position == 1)).all()} if ids else {}
    output = []
    for row in rows:
        item = _serialize(row)
        result, analysis = results.get(row.id), analyses.get(row.id)
        item["result"] = ({"home_score": result.home_score, "away_score": result.away_score,
                           "status": result.status, "verified_at": result.verified_at,
                           "result_source": result.result_source} if result else None)
        item["analysis_summary"] = ({"analysis_status": analysis.analysis_status,
                                     "signal": analysis.final_decision,
                                     "analysis_timestamp": analysis.analysis_timestamp,
                                     "model_version": analysis.model_version} if analysis else None)
        output.append(item)
    return output


@router.get("/matches/{match_id}")
def match_detail(match_id: UUID, db: Session = Depends(get_db)) -> dict:
    match = db.get(ActiveMatch, match_id)
    if match is None:
        raise HTTPException(status_code=404, detail="MATCH_NOT_FOUND")
    data = _serialize(match)
    now = datetime.now(timezone.utc)
    odds_rows = db.scalars(select(ActiveOdds).where(
        ActiveOdds.match_id == match_id, ActiveOdds.captured_at <= now
    ).order_by(ActiveOdds.captured_at.desc()).limit(1000)).all()
    bookmaker_ids = {row.bookmaker_entity_id for row in odds_rows if row.bookmaker_entity_id is not None}
    bookmakers = {row.id: row for row in db.scalars(select(Bookmaker).where(Bookmaker.id.in_(bookmaker_ids))).all()} if bookmaker_ids else {}
    odds = []
    for row in odds_rows:
        snapshot = _serialize(row)
        snapshot["price"] = snapshot["odds"]
        entity = bookmakers.get(row.bookmaker_entity_id)
        snapshot["bookmaker_entity"] = ({"bookmaker_id": str(entity.id), "name": entity.name,
                                         "source": entity.source, "country": entity.country,
                                         "active": entity.active} if entity else None)
        odds.append(snapshot)
    summary, live = project_odds_snapshots(odds_rows, kickoff=match.start_time,
                                           match_status=match.status, as_of=now)
    data["odds"] = summary
    data["odds_summary"] = summary
    data["live_odds"] = live
    data["current_odds"] = [item["latest"] for item in summary]
    data["opening_odds"] = [item["opening"] for item in summary]
    data["closing_odds"] = [item["closing"] for item in summary if item["closing"] is not None]
    data["odds_history"] = odds
    return data








@router.get("/analysis/{match_id}/statistics")
def match_statistics(match_id: UUID, db: Session = Depends(get_db)) -> dict:
    match = db.get(ActiveMatch, match_id)
    if match is None:
        raise HTTPException(status_code=404, detail="MATCH_NOT_FOUND")
    cutoff = datetime.now(timezone.utc)
    history = _verified_history(db, cutoff=cutoff)
    r2 = _r2_history(match, as_of=cutoff)
    return _statistics_for_match(match, history + r2["rows"], as_of=cutoff)


@router.get("/analysis/{match_id}/historical")
def match_historical(match_id: UUID, db: Session = Depends(get_db)) -> dict:
    match = db.get(ActiveMatch, match_id)
    if match is None:
        raise HTTPException(status_code=404, detail="MATCH_NOT_FOUND")
    cutoff = datetime.now(timezone.utc)
    odds = db.scalars(select(ActiveOdds).where(ActiveOdds.match_id == match_id,
        ActiveOdds.captured_at <= cutoff).order_by(ActiveOdds.captured_at.desc()).limit(1000)).all()
    result = _r2_history(match, as_of=cutoff, odds_rows=odds)
    result.pop("rows", None)
    return result


@router.get("/analysis/{match_id}")
def match_analysis(match_id: UUID, db: Session = Depends(get_db)) -> dict:
    match = db.get(ActiveMatch, match_id)
    if match is None:
        raise HTTPException(status_code=404, detail="MATCH_NOT_FOUND")
    stored = db.scalar(select(MatchAnalysis).where(MatchAnalysis.match_id == match_id)
                       .order_by(MatchAnalysis.analysis_timestamp.desc()).limit(1))
    if stored is not None:
        import json
        return json.loads(stored.analysis_output)
    cutoff = datetime.now(timezone.utc)
    history = _verified_history(db, cutoff=cutoff)
    odds_rows = db.scalars(select(ActiveOdds).where(ActiveOdds.match_id == match_id,
        ActiveOdds.captured_at <= cutoff).order_by(ActiveOdds.captured_at.desc()).limit(1000)).all()
    r2 = _r2_history(match, as_of=cutoff, odds_rows=odds_rows)
    statistics = _statistics_for_match(match, history + r2["rows"], as_of=cutoff)
    return {"match_id": str(match_id), "analysis_timestamp": cutoff,
            "model_version": None, "feature_version": "canonical-1", "feature_snapshot": [],
            "statistics": statistics,
            "historical": {"status": r2["status"], "sample_size": r2.get("sample_size", 0),
                           "distribution": (r2.get("similarity") or {}).get("distribution")},
            "value": {"status": "MODEL_PROBABILITY_UNAVAILABLE", "value": None},
            "ai": {"status": "AI_UNAVAILABLE", "summary": None},
            "final": {"signal": "NO BET", "score": None, "confidence": "INSUFFICIENT",
                      "risk": "UNKNOWN", "reasons": no_bet_reasons(
                          sample_size=statistics["home"]["form_5"]["sample_size"], value=None,
                          data_status="HEALTHY" if statistics["status"] == "AVAILABLE" else "PARTIAL",
                          ) + ["NO_VERIFIED_MODEL_OUTPUT"] + ([] if r2.get("status") == "AVAILABLE" else [r2["status"]])}}




@router.post("/analysis/{match_id}/run")
def run_match_analysis(match_id: UUID, db: Session = Depends(get_db)) -> dict:
    match = db.get(ActiveMatch, match_id)
    if match is None:
        raise HTTPException(status_code=404, detail="MATCH_NOT_FOUND")
    return _run_analysis(db, match)


@router.get("/scanner/status")
def scanner_status(db: Session = Depends(get_db)) -> dict:
    now = datetime.now(timezone.utc)
    total = db.scalar(select(func.count()).select_from(ActiveMatch).where(ActiveMatch.start_time >= now)) or 0
    provider = provider_health()
    completed = db.scalar(select(func.count()).select_from(MatchAnalysis).where(
        MatchAnalysis.analysis_timestamp >= datetime.combine(now.date(), datetime.min.time(), tzinfo=timezone.utc))) or 0
    return {"status": "READY" if provider["status"] == "PROVIDER_OK" and total else "DEGRADED",
            "as_of": now, "upcoming_matches": total, "provider_status": provider["status"],
            "analysis_status": "AVAILABLE" if completed else "NOT_RUN",
            "analyzed": completed, "signals": None, "no_bet": None}


@router.get("/scanner/results")
def scanner_results(db: Session = Depends(get_db), limit: int = 200) -> list[dict]:
    now = datetime.now(timezone.utc)
    matches = db.scalars(select(ActiveMatch).where(ActiveMatch.start_time >= now,
        ActiveMatch.expires_at > now).order_by(ActiveMatch.start_time).limit(max(1, min(limit, 500)))).all()
    rows = []
    for match in matches:
        odds = db.scalars(select(ActiveOdds).where(ActiveOdds.match_id == match.id,
            ActiveOdds.captured_at <= now, ActiveOdds.expires_at > now)).all()
        rows.append({"id": str(match.id), "provider_match_id": match.provider_match_id,
                     "home_team": match.home_team, "away_team": match.away_team,
                     "start_time": (match.start_time.replace(tzinfo=timezone.utc)
                                    if match.start_time.tzinfo is None else match.start_time),
                     "ingested_at": (match.last_updated_at.replace(tzinfo=timezone.utc)
                                     if match.last_updated_at and match.last_updated_at.tzinfo is None else match.last_updated_at),
                     "odds": [{"captured_at": (row.captured_at.replace(tzinfo=timezone.utc)
                                                 if row.captured_at.tzinfo is None else row.captured_at), "period": row.period,
                               "status": row.status} for row in odds]})
    readiness = scan_matches(rows, as_of=now)
    match_ids = [match.id for match in matches]
    analyses = db.scalars(select(MatchAnalysis).where(MatchAnalysis.match_id.in_(match_ids))
                          .order_by(MatchAnalysis.analysis_timestamp.desc())).all() if match_ids else []
    latest: dict[str, MatchAnalysis] = {}
    for analysis in analyses:
        latest.setdefault(str(analysis.match_id), analysis)
    import json
    output = []
    for item in readiness:
        stored = latest.get(str(item["match_id"]))
        output.append(json.loads(stored.analysis_output) if stored is not None else item)
    return output


@router.post("/scanner/run")
def run_scanner(db: Session = Depends(get_db), limit: int = 50) -> dict:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    interval = max(60, settings.worker_scanner_interval_seconds)
    slot_start = datetime.fromtimestamp(int(now.timestamp() // interval) * interval, tz=timezone.utc)
    from app.jobs.ledger import SQLLedger
    from app.jobs.tasks import run_task

    outcome = run_task("scheduled_scan", f"scheduled_scan:{slot_start.isoformat()}", SQLLedger(db), limit=limit)
    if outcome.get("reason") == "IDEMPOTENT_DUPLICATE":
        return {"status": "SKIPPED", **outcome}
    if outcome.get("status") == "SUCCESS":
        outcome["status"] = "COMPLETED"
    return outcome


@router.get("/provider/leagues")
def provider_leagues() -> list[dict]:
    settings = get_settings()
    provider = None
    try:
        provider = create_provider(settings)
        return ProviderCaller(provider, requests_per_minute=settings.provider_requests_per_minute,
                              max_retries=settings.provider_retry_count).call("get_leagues")
    except ProviderFailure as exc:
        raise HTTPException(status_code=503, detail=exc.code) from None
    finally:
        close = getattr(provider, "close", None)
        if callable(close):
            close()


@router.get("/provider/leagues/{league_id}/seasons")
def provider_seasons(league_id: str) -> list[dict]:
    settings = get_settings()
    provider = None
    try:
        provider = create_provider(settings)
        return ProviderCaller(provider, requests_per_minute=settings.provider_requests_per_minute,
                              max_retries=settings.provider_retry_count).call("get_seasons", league_id)
    except ProviderFailure as exc:
        raise HTTPException(status_code=503, detail=exc.code) from None
    finally:
        close = getattr(provider, "close", None)
        if callable(close):
            close()


@router.get("/bookmakers")
def bookmakers(db: Session = Depends(get_db)) -> list[dict]:
    rows = db.scalars(select(Bookmaker).order_by(Bookmaker.name)).all()
    return [{"bookmaker_id": str(row.id), "provider": row.provider,
             "provider_bookmaker_id": row.provider_bookmaker_id, "name": row.name,
             "source": row.source, "country": row.country, "active": row.active}
            for row in rows]


@router.get("/predictions")
def list_predictions(db: Session = Depends(get_db), limit: int = 100) -> list[dict]:
    rows = db.scalars(select(Prediction).where(Prediction.expires_at > datetime.now(timezone.utc)).order_by(Prediction.created_at.desc()).limit(max(1, min(limit, 500)))).all()
    return [_serialize(row) for row in rows]


@router.get("/coupons")
def list_coupons(db: Session = Depends(get_db), limit: int = 100) -> list[dict]:
    rows = db.scalars(select(Coupon).where(Coupon.expires_at > datetime.now(timezone.utc)).order_by(Coupon.created_at.desc()).limit(max(1, min(limit, 500)))).all()
    result = []
    for coupon in rows:
        item = _serialize(coupon)
        item["items"] = [_serialize(row) for row in db.scalars(select(CouponItem).where(CouponItem.coupon_id == coupon.id)).all()]
        result.append(item)
    return result


def _daily_metrics(db: Session, limit: int) -> list[dict]:
    rows = db.scalars(select(DailyMetric).order_by(DailyMetric.date.desc()).limit(max(1, min(limit, 365)))).all()
    return [_serialize(row) for row in reversed(rows)]


@router.get("/performance")
def performance(db: Session = Depends(get_db), limit: int = 90) -> list[dict]:
    return _daily_metrics(db, limit)


@router.get("/metrics/daily")
def daily_metrics(db: Session = Depends(get_db), limit: int = 90) -> list[dict]:
    return _daily_metrics(db, limit)


@router.get("/lessons")
def lessons(db: Session = Depends(get_db), limit: int = 100) -> list[dict]:
    rows = db.scalars(select(Lesson).order_by(Lesson.created_at.desc()).limit(max(1, min(limit, 500)))).all()
    return [_serialize(row) for row in rows]
