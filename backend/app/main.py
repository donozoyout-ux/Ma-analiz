from os import getenv
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import health, router
from app.api.connections import router as connections_router
from app.api.match_center import router as match_center_router
from app.api.european_cups import router as european_cups_router
from app.api.source_bulletin import router as source_bulletin_router
from app.api.r2_daily_bulletin import router as r2_daily_bulletin_router
from app.api.advanced_match_analysis import router as advanced_match_analysis_router
from app.api.daily_prediction import (
    feed_router as daily_prediction_feed_router, fixture_router, router as daily_prediction_router,
)
from app.api.r2_match_analysis import router as r2_match_analysis_router
from app.api.team_performance_r2 import router as r2_team_performance_router
from app.api.local_archive import router as local_archive_router
from app.api.v65_prediction import router as v65_prediction_router
from app.api.v66_worker import router as v66_worker_router
from app.api.bundesliga_analysis import router as bundesliga_analysis_router
from app.api.bundesliga_analysis import multi_router as league_performance_router
from app.core.config import get_settings
from app.api.v6_preview import router as v6_read_only_router
from app.api import public_views

@asynccontextmanager
async def lifespan(app):
    if getenv("MA_ANALIZ_PRELOAD_R2") == "1":
        from app.storage.v6610 import batch, enabled
        from app.api.local_archive import archive_data
        if not enabled() or getenv("MA_ANALIZ_R2_READ_ONLY") != "1":
            raise RuntimeError("READ_ONLY_R2_REQUIRED")
        try:
            state = batch()
            if not state.get("analyses"):
                raise RuntimeError("R2_ANALYSES_REQUIRED")
            archive_data()
        except Exception as exc:
            raise RuntimeError(f"R2_PRELOAD_FAILED ({type(exc).__name__})") from None
    yield


app = FastAPI(title="Maç Analiz API", version="0.1.0", lifespan=lifespan)
origins = [s.strip() for s in get_settings().cors_origins.split(",") if s.strip()]
origins = [origin if "://" in origin else f"https://{origin}" for origin in origins]
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET", "POST"], allow_headers=["*"])


@app.middleware("http")
async def read_only_web_process(request: Request, call_next):
    if public_views.enabled():
        return await public_views.serve(request, call_next)
    if (getenv("MA_ANALIZ_WEB_READ_ONLY") == "true" or getenv("MA_ANALIZ_STORAGE_MODE") == "r2_only") and request.method not in {"GET", "HEAD", "OPTIONS"}:
        return JSONResponse({"detail": "READ_ONLY_BETA"}, status_code=405, headers={"Allow": "GET, HEAD, OPTIONS"})
    return await call_next(request)


@app.get("/health/live", include_in_schema=False)
async def liveness() -> dict[str, str]:
    """Process-only probe; deliberately performs no dependency checks."""
    return {"status": "ok"}


app.get("/health")(health)
app.include_router(router, prefix="/api/v1")
app.include_router(router, prefix="/api")

app.include_router(connections_router, prefix="/api/v1")
app.include_router(match_center_router, prefix="/api/v1")

app.include_router(european_cups_router, prefix="/api/v1")

app.include_router(source_bulletin_router, prefix="/api/v1")
app.include_router(r2_daily_bulletin_router, prefix="/api/v1")
app.include_router(v6_read_only_router, prefix="/api/v1")
app.include_router(advanced_match_analysis_router, prefix="/api/v1")
app.include_router(daily_prediction_router, prefix="/api/v1")
app.include_router(daily_prediction_feed_router, prefix="/api/v1")
app.include_router(fixture_router, prefix="/api/v1")
app.include_router(r2_match_analysis_router, prefix="/api/v1")
app.include_router(r2_team_performance_router, prefix="/api/v1")
app.include_router(local_archive_router, prefix="/api/v1")
app.include_router(v65_prediction_router, prefix="/api/v1")
app.include_router(v66_worker_router, prefix="/api/v1")

app.include_router(bundesliga_analysis_router, prefix="/api/v1")
app.include_router(league_performance_router, prefix="/api/v1")

from app.api.bundesliga_r2_archive import router as bundesliga_r2_archive_router
app.include_router(bundesliga_r2_archive_router, prefix="/api/v1")

from app.api.es_en_r2_archive import router as es_en_r2_archive_router
app.include_router(es_en_r2_archive_router, prefix="/api/v1")
from app.api.european_league_r2 import router as european_league_r2_router
app.include_router(european_league_r2_router, prefix="/api/v1")

from app.api.tr_r2_archive import router as turkish_r2_archive_router
app.include_router(turkish_r2_archive_router, prefix="/api/v1")


@app.get("/api/v1/v75/performance")
def primary_performance():
    from app.storage.v6610 import batch
    from app.jobs.v6610_daily import clock, IST
    if getenv("MA_ANALIZ_V75") != "1":
        return {"stats": {}}
    extra = batch().get("v75", {})
    if extra.get("day") != str(clock().astimezone(IST).date()):
        return {"stats": {}}
    return {"stats": extra["stats"]}
