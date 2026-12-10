"""Read-only entry points for rule-based archive analysis and retrospective lessons."""
from contextvars import ContextVar
from datetime import date, datetime
import re

from botocore.config import Config
from fastapi import APIRouter, HTTPException, Query

from app.api.analysis_technical import attach_team_metrics
from app.analysis.verified_read_cache import VerifiedReadCache
from app.core.config import get_settings
from app.archive.v6_cc0 import APPROVED_MANIFEST_SHA256
from app.analysis.r2_match_analysis import (
    ISTANBUL, LEAGUES, available_seasons, compare, cutoff_at, deduplicate, evaluate, read_snapshot, team_key,
)
from app.api.bundesliga_r2_archive import BUCKET
from app.jobs.european_league_r2 import SEASONS, source_block
from app.storage.r2 import R2ObjectStore

router = APIRouter(prefix="/analysis/r2", tags=["R2 match analysis"])
# Production-only 30-second cache. No errors or unverified archive reads cached.
_VERIFIED_SEASONS = VerifiedReadCache(ttl_seconds=30, max_entries=12)
READ_METRICS = ContextVar("analysis_read_metrics", default=None)


class MeasuredReads:
    def __init__(self, store, metrics):
        self.store = store
        self.metrics = metrics

    def __getattr__(self, name):
        operation = getattr(self.store, name)
        if name not in {"list_objects", "head_object", "get_object", "list_objects_bounded", "get_object_bounded"}:
            return operation

        def measured(*args):
            self.metrics["r2_reads"] += 1
            return operation(*args)
        return measured


def measured_store(store):
    metrics = READ_METRICS.get()
    if metrics is None:
        return store
    events = getattr(getattr(getattr(store, "client", None), "meta", None), "events", None)
    if events is None:
        return MeasuredReads(store, metrics)

    def count_request(**kwargs):
        metrics["r2_reads"] += 1

    events.register("before-send.s3", count_request)
    return store


def load(league: str, season: str, *, staged_scope=False):
    settings = get_settings()
    legacy_scope = league in LEAGUES and season in available_seasons(league)
    staged_scope = (staged_scope and settings.v6_cc0_reader_enabled and
                    re.fullmatch(r"[a-z0-9.]{1,32}", league) and re.fullmatch(r"[0-9]{4}(?:-[0-9]{4})?", season))
    if not (legacy_scope or staged_scope):
        raise HTTPException(422, detail="UNSUPPORTED_ARCHIVE_SCOPE")
    if not legacy_scope and league in LEAGUES and season in SEASONS and source_block(league, season):
        raise HTTPException(422, detail="UNSUPPORTED_ARCHIVE_SCOPE")
    try:
        cc0_sha = None
        if getattr(settings, "v6_cc0_reader_enabled", False):
            cc0_sha = settings.v6_cc0_manifest_sha256
            if cc0_sha != APPROVED_MANIFEST_SHA256:
                raise ValueError("V6_CC0_MANIFEST_NOT_APPROVED")
        store = R2ObjectStore(client_config=Config(connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 1}))
        try:
            if store.bucket != BUCKET:
                raise ValueError("ARCHIVE_BUCKET_MISMATCH")
            metrics = READ_METRICS.get()

            def read():
                if metrics is not None:
                    metrics["season_cache"] = "MISS"
                reader = measured_store(store)
                if cc0_sha is not None:
                    rows = read_snapshot(reader, league, season, cc0_manifest_sha256=cc0_sha)
                    if not legacy_scope and not rows:
                        raise HTTPException(422, detail="UNSUPPORTED_ARCHIVE_SCOPE")
                    return rows
                return read_snapshot(reader, league, season)

            if settings.app_env.strip().lower() == "production":
                if metrics is not None:
                    metrics["season_cache"] = "HIT"
                return _VERIFIED_SEASONS.get((store.bucket, league, season, cc0_sha), read)
            return read()
        finally:
            store.client.close()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, detail="VERIFIED_ARCHIVE_UNAVAILABLE") from exc


@router.get("/teams")
def teams(league: str, season: str):
    rows = load(league, season)
    names = {row[side] for row in rows for side in ("home_team", "away_team")}
    fixtures = [{key: row[key] for key in ("id", "date", "home_team", "away_team")} for row in reversed(rows)]
    return {"teams": sorted(names, key=team_key), "fixtures": fixtures}


@router.get("/compare")
def match_comparison(league: str, season: str, day: date,
                     home: str = Query(min_length=1, max_length=150),
                     away: str = Query(min_length=1, max_length=150), include_technical: bool = False):
    now = datetime.now(ISTANBUL)
    if not team_key(home) or not team_key(away) or team_key(home) == team_key(away):
        raise HTTPException(422, detail="INVALID_COMPARISON_SCOPE")
    rows = load(league, season)
    names = {team_key(row[side]): row[side] for row in rows for side in ("home_team", "away_team")}
    if team_key(home) not in names or team_key(away) not in names:
        raise HTTPException(422, detail="UNKNOWN_ARCHIVE_TEAM")
    history, unavailable = history_for(league, season, rows)
    fixture = any(row["date"] == day.isoformat() and team_key(row["home_team"]) == team_key(home)
                  and team_key(row["away_team"]) == team_key(away) for row in rows)
    report = compare(history, names[team_key(home)], names[team_key(away)], day, as_of=now)
    if include_technical:
        attach_team_metrics(report.get("teams", report.get("profiles", [])), league, season, min(now, cutoff_at(day)))
    return {**report,
            "fixture_in_archive": fixture, "unavailable_seasons": unavailable}


def history_for(league, season, target_rows):
    history, unavailable = list(target_rows), []
    for earlier in available_seasons(league):
        if earlier >= season:
            break
        try:
            history.extend(load(league, earlier))
        except HTTPException as exc:
            if exc.status_code != 503:
                raise
            unavailable.append(earlier)
    return deduplicate(history), unavailable


@router.get("/lessons")
def historical_lessons(league: str, season: str):
    rows = load(league, season)
    history, unavailable = history_for(league, season, rows)
    today = datetime.now(ISTANBUL).date().isoformat()
    return {**evaluate([row for row in rows if row["date"] < today], history),
            "unavailable_seasons": unavailable}
