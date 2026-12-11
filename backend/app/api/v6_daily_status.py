"""Read-only operational summaries for the V6 System and Performance screens."""
from contextlib import contextmanager
from datetime import datetime
import json
import re

from botocore.config import Config
from fastapi import APIRouter
from sqlalchemy import select

from app.analysis.verified_read_cache import VerifiedReadCache
from app.api.daily_fixtures import ISTANBUL, read_db
from app.api.v6_preview import check_release
from app.archive.v6_daily_records import ROOT, read_checked
from app.jobs.european_league_r2 import BUCKET
from app.models import JobRun
from app.storage.r2 import R2ObjectStore

router = APIRouter(tags=["V6 daily operations"])
CACHE = VerifiedReadCache(ttl_seconds=30, max_entries=1)
JOB_TYPES = ("v6_daily_collect", "v6_daily_tick", "v6_daily_report")


def load_status():
    try:
        with contextmanager(read_db)() as session:
            recent = session.scalars(select(JobRun).where(JobRun.job_type.in_(JOB_TYPES))
                                     .order_by(JobRun.started_at.desc()).limit(20)).all()
            # Keep each phase discoverable even if frequent ticks dominate the activity list.
            completed = {kind: session.scalar(select(JobRun).where(
                JobRun.job_type == kind, JobRun.status.in_(("SUCCESS", "PARTIAL")),
            ).order_by(JobRun.started_at.desc()).limit(1)) for kind in JOB_TYPES}
            last_archive = session.scalar(select(JobRun.finished_at).where(
                JobRun.job_type == "v6_daily_tick", JobRun.status.in_(("SUCCESS", "PARTIAL")),
                JobRun.records_written > 0).order_by(JobRun.finished_at.desc()).limit(1))
            jobs = [{"phase": r.job_type.removeprefix("v6_daily_"), "state": r.status,
                     "started_at": r.started_at.isoformat(), "finished_at": r.finished_at.isoformat()
                     if r.finished_at else None, "error_code": r.error_code} for r in recent]
            keys = {}
            for kind, row in completed.items():
                if row is None:
                    continue
                phase = kind.removeprefix("v6_daily_")
                run_id = row.idempotency_key.removeprefix(kind + ":")
                if re.fullmatch(r"[a-zA-Z0-9-]{1,64}", run_id):
                    day = row.started_at.astimezone(ISTANBUL).date()
                    keys[phase] = f"{ROOT}reports/phase={phase}/date={day}/{run_id}.json"
    except Exception:
        return {"status": "OPERATIONS_SQL_UNAVAILABLE", "jobs": [], "reports": {}}
    result = {"status": "AVAILABLE" if jobs else "NO_RUNS_RECORDED", "jobs": jobs, "reports": {},
              "last_archive": last_archive.isoformat() if last_archive else None}
    if not keys:
        return result
    store = None
    try:
        store = R2ObjectStore(client_config=Config(connect_timeout=2, read_timeout=3,
                                                   retries={"total_max_attempts": 1}))
        if store.bucket != BUCKET:
            raise ValueError("V6_BUCKET_MISMATCH")
        for phase, key in keys.items():
            payload, _ = read_checked(store, key)
            if payload is None:
                raise ValueError("OPERATIONS_REPORT_MISSING")
            report = json.loads(payload)
            if report.get("phase") != phase:
                raise ValueError("OPERATIONS_REPORT_SCOPE")
            # Public projection excludes match-level quarantine, evidence and candidate identifiers.
            result["reports"][phase] = {field: report[field] for field in (
                "day", "finished_at", "active_matches", "pending_final_verification", "quota",
                "verified_archives", "prediction_decisions", "performance", "pending_predictions",
                "daily_predictions", "incomplete_archives", "bulletin_issues") if field in report}
    except Exception:
        result["status"] = "OPERATIONS_REPORT_UNAVAILABLE"
    finally:
        if store is not None:
            store.client.close()
    return result


@router.get("/v6-daily-status")
def v6_daily_status():
    check_release()
    return CACHE.get(("v6-daily-status",), load_status)
