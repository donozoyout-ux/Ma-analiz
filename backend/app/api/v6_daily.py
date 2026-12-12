"""Read an operational snapshot. This router never runs a collection job."""
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from os import getenv

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError

from app.db import session
from app.db.v6_daily import grades, matches, predictions, runs
from app.jobs.v6_store import performance
from app.providers.v6_daily import ISTANBUL

router = APIRouter(prefix="/v6/daily", tags=["V6 daily data"])


def today():
    return datetime.now(ISTANBUL).date()


def start(day):
    return datetime.combine(day, time.min, ISTANBUL)


def read_connection():
    if getenv("V6_DAILY_READ_ENABLED") != "1":
        raise HTTPException(404, detail="V6_DAILY_DISABLED")
    if session.SessionLocal is None:
        raise HTTPException(503, detail="V6_DAILY_DATABASE_UNAVAILABLE")
    try:
        with session.SessionLocal() as db, db.begin():
            db.execute(text("SET TRANSACTION READ ONLY"))
            db.execute(text("SET LOCAL statement_timeout = '5s'"))
            yield db
    except SQLAlchemyError as exc:
        raise HTTPException(503, detail="V6_DAILY_DATABASE_UNAVAILABLE") from exc


def last(db, jobs):
    return db.execute(select(runs).where(
        runs.c.job.in_(jobs), runs.c.finished_at.is_not(None), runs.c.status != "DEFERRED",
    ).order_by(runs.c.id.desc()).limit(1)).mappings().first()


@router.get("/matches")
def fixtures(day: date | None = None, days: int = Query(1, ge=1, le=8),
             limit: int = Query(250, ge=1, le=400), offset: int = Query(0, ge=0, le=10000),
             db=Depends(read_connection)):
    day = day or today()
    now = today()
    if not now - timedelta(days=90) <= day <= now + timedelta(days=8 - days):
        raise HTTPException(422, detail="V6_DAILY_DATE_OUT_OF_RANGE")
    query = select(matches).where(matches.c.kickoff >= start(day),
                                  matches.c.kickoff < start(day + timedelta(days=days)))
    rows = db.execute(query.order_by(matches.c.kickoff, matches.c.id).limit(limit + 1).offset(offset)).mappings().all()
    collection = last(db, ("fixtures", "fixture-recheck"))
    coverage = collection["report"].get("coverage", []) if collection else []
    report = []
    for source in coverage:
        counts = source.get("counts")
        summary = dict(source)
        if counts is not None:
            first = date.fromisoformat(collection["report"]["first_day"])
            end = date.fromisoformat(collection["report"]["last_day"])
            window = [day + timedelta(days=i) for i in range(days)]
            summary["counts"] = {d.isoformat(): counts.get(d.isoformat(), 0) for d in window if first <= d <= end}
            summary["status"] = ("AVAILABLE" if any(summary["counts"].values()) else "NO_MATCHES") if (
                len(summary["counts"]) == days) else "WINDOW_NOT_FULLY_OBSERVED"
        report.append(summary)
    return {
        "day": day, "days": days, "timezone": "Europe/Istanbul", "coverage": report,
        "final_publication_enabled": getenv("V6_DAILY_FINAL_READ_ENABLED") == "1",
        "next_offset": offset + limit if len(rows) > limit else None,
        "matches": [public_match(row) for row in rows[:limit]],
    }


def public_match(row):
    problem = (row["quarantine"] or {}).get("reason")
    identity_held = problem in {"AMBIGUOUS_MATCH_IDENTITY", "IDENTITY_CONFLICT", "FINAL_IDENTITY_OR_KICKOFF_CONFLICT"}
    final_enabled = getenv("V6_DAILY_FINAL_READ_ENABLED") == "1"
    final = row["final"] if final_enabled and not problem else None
    match_status = row["status"]
    played = match_status in {"VERIFIED_FINAL", "PENDING_FINAL"}
    final_status = ("QUARANTINED" if problem else "VERIFIED_FINAL" if final else
                    "PUBLICATION_DISABLED" if row["final"] else "PENDING_VERIFICATION" if played else "NOT_FINAL")
    legacy_status = "QUARANTINED" if problem else "PENDING_FINAL" if played and not final else match_status
    source_set = {key: item["licence"] for key, item in row["sources"].items()}
    if final:
        source_set.update((item["source"], item["licence"]) for item in final["evidence"])
    attribution = {"bzzoiro": "BSD (Bzzoiro)", "openligadb": "Data: OpenLigaDB (openligadb.de), ODbL 1.0",
                   "openfootball": "OpenFootball, CC0 1.0"}
    return {
        "id": row["id"], "league": row["league"], "season": row["season"],
        "home_team": row["home"], "away_team": row["away"], "kickoff": row["kickoff"],
        "status": legacy_status, "first_seen": row["first_seen"],
        "fixture_status": "PLAYED" if played else match_status,
        "fixture_publication": "HELD_IDENTITY" if identity_held else "AVAILABLE", "final_status": final_status,
        "last_seen": row["last_seen"], "verified_at": row["verified_at"] if final else None,
        "score": final["score"] if final else None, "half_time": final["half_time"] if final else None,
        "statistics": {key: val if final else None for key, val in row["statistics"].items()
                       if key not in ("odds", "handicap")},
        "sources": [{"provider": key, "licence": licence, "attribution": attribution[key]}
                    for key, licence in sorted(source_set.items())],
    }


@router.get("/operations")
def operations(db=Depends(read_connection)):
    active = db.scalar(select(func.count()).select_from(matches))
    pending = db.scalar(select(func.count()).select_from(matches).where(matches.c.status == "PENDING_FINAL"))
    held = db.scalar(select(func.count()).select_from(matches).where(matches.c.quarantine.is_not(None)))
    collected = last(db, ("fixtures", "fixture-recheck"))
    applied = last(db, ("active-matches",))
    finalized = last(db, ("results",))
    archived = last(db, ("archive",))
    latest_ids = select(func.max(runs.c.id)).group_by(runs.c.job)
    latest = select(runs).where(runs.c.id.in_(latest_ids)).order_by(runs.c.job)
    automation = [{"job": row["job"], "status": row["status"], "started_at": row["started_at"],
                   "finished_at": row["finished_at"], "run_id": row["id"]}
                  for row in db.execute(latest).mappings()]
    last_archive_at = db.scalar(select(func.max(matches.c.archive["archived_at"].astext)))
    return {
        "active_postgres_matches": active, "pending_final_verifications": pending,
        "quarantined_matches": held, "last_collection": summarize(collected),
        "last_archive_run": summarize(archived), "last_r2_archive_at": last_archive_at,
        "last_active_ingest": summarize(applied), "last_final_verification": summarize(finalized),
        "quota": max((row for row in (collected, finalized) if row), key=lambda row: row["id"],
                     default={"report": {}})["report"].get("quota"), "automation": automation,
    }


def summarize(row):
    if row is None:
        return None
    return {key: row[key] for key in ("id", "job", "status", "started_at", "finished_at", "report")}


@router.get("/predictions")
def daily_predictions(day: date | None = None, limit: int = Query(250, ge=1, le=400),
                      offset: int = Query(0, ge=0, le=10000), db=Depends(read_connection)):
    day = day or today()
    if day == date.max:
        raise HTTPException(422, detail="V6_DAILY_DATE_OUT_OF_RANGE")
    query = select(predictions).where(predictions.c.kickoff >= start(day),
                                     predictions.c.kickoff < start(day + timedelta(days=1))).order_by(
        predictions.c.kickoff, predictions.c.match_id, predictions.c.model,
    ).limit(limit + 1).offset(offset)
    rows = db.execute(query).mappings().all()
    evaluated = defaultdict(list)
    match_ids = {row["match_id"] for row in rows[:limit]}
    if match_ids:
        for match_id, model, market in db.execute(select(
            grades.c.match_id, grades.c.model, grades.c.market,
        ).where(grades.c.match_id.in_(match_ids))):
            evaluated[match_id, model].append(market)
    return {"day": day, "next_offset": offset + limit if len(rows) > limit else None,
            "predictions": [{**row, "output": row["output"] if row["publishable"] else None,
                             "evaluated_markets": sorted(evaluated[row["match_id"], row["model"]])}
                            for row in rows[:limit]]}


@router.get("/performance")
def model_performance(days: int = Query(7, ge=7, le=90), db=Depends(read_connection)):
    if days not in (7, 30, 90):
        raise HTTPException(422, detail="V6_DAILY_PERFORMANCE_WINDOW")
    end = today() + timedelta(days=1)
    first = end - timedelta(days=days)
    return {"days": days, "from_day": first, "through_day": end - timedelta(days=1),
            "timezone": "Europe/Istanbul", "models": performance(db, start(first), start(end))}
