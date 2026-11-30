"""Public projection of verified V4 publications. No mutation routes."""
from functools import lru_cache
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import create_engine, exists, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.analysis.prediction_ledger_v4 import ledger_readiness
from app.analysis.prediction_ledger_projection import metrics, public_record, trust_registry, verified_event
from app.core.config import get_settings
from app.jobs.prediction_bundle_v4 import BUNDLE
from app.jobs.prediction_ledger_evidence import require_runtime_role
from app.models.prediction_ledger import PredictionEvidence as E, PredictionPublication as P

router = APIRouter(prefix="/analysis/v4", tags=["Prediction ledger V4"])


@lru_cache(maxsize=1)
def read_engine(connection):
    return create_engine(connection, pool_pre_ping=True, pool_size=2, max_overflow=1,
                         connect_args={"connect_timeout": 4, "options": "-c statement_timeout=5000"})


def read_ledger():
    settings = get_settings()
    if not settings.prediction_ledger_reader_url or not settings.prediction_ledger_trust:
        yield None
        return
    try:
        url = make_url(settings.prediction_ledger_reader_url.get_secret_value())
        if url.get_backend_name() != "postgresql":
            raise ValueError("POSTGRESQL_REQUIRED")
        engine = read_engine(url.set(drivername="postgresql+psycopg"))
        policies = trust_registry(settings.prediction_ledger_trust)
        with Session(engine) as session:
            session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
            require_runtime_role(session, "ma_ledger_reader")
            yield session, policies
    except (SQLAlchemyError, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(503, detail="VERIFIED_LEDGER_UNAVAILABLE") from exc


def delivered():
    return select(P).where(P.market == BUNDLE, exists(select(1).where(E.publication_id == P.id, E.kind == "DELIVERY")))


def project(context, stmt):
    session, policies = context
    publications = session.scalars(stmt).all()
    if not publications:
        return [], 0
    events = session.scalars(select(E).where(E.publication_id.in_([p.id for p in publications]))
                             .order_by(E.received_at, E.id)).all()
    by_publication = {}
    for event in events:
        by_publication.setdefault(event.publication_id, []).append(event)
    return [record for publication in publications if (record := public_record(
        publication, by_publication.get(publication.id, []), policies))], len(publications)


@router.get("/ledger-readiness")
def readiness(context=Depends(read_ledger)):
    report = ledger_readiness()
    if context:
        context[0].execute(select(P.id, P.snapshot).limit(0))
        return {**report, "status": "READ_ONLY", "verified_publications": None}
    return report


@router.get("/ledger")
def ledger(league: str | None = Query(None, max_length=16), season: str | None = Query(None, max_length=9),
           limit: int = Query(30, ge=1, le=100), offset: int = Query(0, ge=0, le=10000),
           context=Depends(read_ledger)):
    if not context:
        return {"status": "NOT_CONFIGURED", "items": [], "next_offset": None}
    stmt = delivered()
    if league:
        stmt = stmt.where(P.league_id == league)
    if season:
        stmt = stmt.where(P.season == season)
    items, scanned = project(context, stmt.order_by(P.published_at.desc(), P.id.desc()).offset(offset).limit(limit))
    return {"status": "AVAILABLE" if items else "NO_VERIFIED_PUBLICATIONS",
            "items": items, "next_offset": offset + limit if scanned == limit and offset + limit <= 10000 else None}


@router.get("/ledger/{id}")
def ledger_detail(id: UUID, context=Depends(read_ledger)):
    if not context:
        raise HTTPException(503, detail="VERIFIED_LEDGER_NOT_CONFIGURED")
    items, _ = project(context, delivered().where(P.id == id))
    if not items:
        raise HTTPException(404, detail="VERIFIED_PUBLICATION_NOT_FOUND")
    session, policies = context
    publication = session.get(P, id)
    events = session.scalars(select(E).where(E.publication_id == id).order_by(E.received_at, E.id)).all()
    history = []
    for event in events:
        try:
            payload = verified_event(event, publication, policies)
        except (KeyError, TypeError, ValueError):
            continue
        status = payload.get("status")
        history.append({"id": event.id, "kind": event.kind, "authority": event.authority,
                        "observed_at": event.observed_at, "payload_sha256": event.payload_sha256,
                        "supersedes_id": event.supersedes_id, "result_status": status,
                        "score": [payload["home_score"], payload["away_score"]] if status == "FINAL" else None})
    return {**items[0], "events": history, "training_ids": publication.snapshot["training_ids"],
            "input_evidence": publication.snapshot["input_evidence"]}


@router.get("/performance")
def performance(league: str | None = Query(None, max_length=16), season: str | None = Query(None, max_length=9),
                model: str | None = Query(None, max_length=80), context=Depends(read_ledger)):
    if not context:
        return {"status": "NOT_EVALUABLE", "reason": "VERIFIED_LEDGER_NOT_CONFIGURED", "groups": []}
    stmt = delivered()
    for column, value in ((P.league_id, league), (P.season, season), (P.model_version, model)):
        if value:
            stmt = stmt.where(column == value)
    items, scanned = project(context, stmt.limit(2001))
    if scanned > 2000:
        raise HTTPException(422, detail="NARROW_LEDGER_PERFORMANCE_SCOPE")
    return metrics(items)
