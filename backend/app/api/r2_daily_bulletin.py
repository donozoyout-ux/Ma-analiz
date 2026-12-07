"""Read-only, date-scoped seven-league fixture bulletin from verified R2 daily manifests.

Archive dates are not live kickoff times. No fabricated timestamps, odds or scores.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from threading import Lock
import json
import re
import time
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query

from app.api.european_league_r2 import archive_receipt, verify_metadata
from app.jobs.european_league_r2 import BUCKET, digest, prefix_for, source_block, source_for, source_versions
from app.jobs.archive_inventory import merge_archives, read_legacy
from app.storage.r2 import R2ObjectStore, parquet_rows

router = APIRouter(tags=["R2 daily fixtures"])
LEAGUES = {
    "de.bl1": "Bundesliga",
    "en.pl": "Premier League",
    "es.1": "La Liga",
    "it.1": "Serie A",
    "fr.1": "Ligue 1",
    "be.1": "Belçika Pro League",
}
TTL_SECONDS = 900
_CACHE: dict[str, tuple[float, dict]] = {}
_LOCK = Lock()


def _season(day: date) -> str:
    year = day.year if day.month >= 7 else day.year - 1
    return f"{year}-{year + 1}"


def read_day(store, league: str, season: str, day: date, *, with_receipt=False) -> list[dict]:
    """Only open manifests for the requested day; verify each receipt and row."""
    source = source_for(league, season)
    prefix = prefix_for(source)
    manifest_prefix = f"{prefix}/manifests/{day.isoformat()}"
    manifests = store.list_objects(manifest_prefix)
    approved = {pin.revision: (rank, pin)
                for rank, pin in enumerate(source_versions(league, season))}
    candidates: dict[int, list[dict]] = {}
    receipts = {}
    raw_hashes: dict[int, str] = {}
    score_evidence: dict[str, tuple[int, int]] = {}
    for obj in manifests:
        manifest_raw = store.get_object(obj.key)
        manifest_sha = digest(manifest_raw)
        legacy = obj.key == f"{manifest_prefix}.json"
        if not legacy and obj.key != f"{manifest_prefix}/{manifest_sha}.json":
            raise ValueError("DAILY_MANIFEST_KEY_MISMATCH")
        manifest_info = verify_metadata(store, obj.key, len(manifest_raw), manifest_sha)
        m = json.loads(manifest_raw)
        if m.get("revision") not in approved:
            raise ValueError("DAILY_UNAPPROVED_REVISION")
        rank, pin = approved[m["revision"]]
        sha = m.get("sha256")
        raw_sha = m.get("raw_sha256")
        if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
            raise ValueError("DAILY_INVALID_SHA")
        if not isinstance(raw_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", raw_sha):
            raise ValueError("DAILY_INVALID_RAW_SHA")
        if raw_hashes.setdefault(rank, raw_sha) != raw_sha:
            raise ValueError("DAILY_SAME_REVISION_CONFLICT")
        key = f"{prefix}/date={day}/" + ("matches.parquet" if legacy else f"slice={sha}.parquet")
        if (m.get("parquet_key") != key or (not legacy and m.get("snapshot_id") != sha)
                or m.get("date") != day.isoformat() or m.get("league") != league
                or m.get("season") != season or m.get("source") != pin.url
                or m.get("licence") != pin.licence or m.get("licence_url") != pin.licence_url):
            raise ValueError("DAILY_SCOPE_MISMATCH")
        payload = store.get_object(key)
        if len(payload) != m.get("size") or digest(payload) != sha:
            raise ValueError("DAILY_PARQUET_SHA_MISMATCH")
        parquet_info = verify_metadata(store, key, len(payload), sha)
        rows = parquet_rows(payload)
        if (not rows or len(rows) != m.get("row_count")
                or len({r["id"] for r in rows}) != len(rows)
                or sum(r["regulation"] is not None for r in rows) != m.get("scores")
                or any(r["date"] != day.isoformat() or r["league"] != league
                       or r["season"] != season or r["source_url"] != pin.url
                       or r["verification"] != "SOURCE_REPORTED" for r in rows)):
            raise ValueError("DAILY_ROWS_INVALID")
        if rank in candidates and candidates[rank] != rows:
            raise ValueError("DAILY_SAME_REVISION_CONFLICT")
        candidates[rank] = rows
        if with_receipt:
            receipts.setdefault(rank, []).append(archive_receipt(pin, m, manifest_info, parquet_info))
        for r in rows:
            if r["regulation"] is not None:
                score = tuple(r["regulation"])
                if score_evidence.setdefault(r["id"], score) != score:
                    raise ValueError("DAILY_SCORE_CONFLICT")
    if not candidates:
        return []
    latest = candidates[max(candidates)]
    ids = {r["id"]: r for r in latest}
    if any(k not in ids or ids[k]["regulation"] is None for k in score_evidence):
        raise ValueError("DAILY_SCORE_REGRESSION")
    if with_receipt:
        proof = min(receipts[max(candidates)], key=lambda r: (
            r["observed_at"] is None, r["observed_at"] or "", r["manifest_key"]))
        return [{**row, "archive_receipt": proof} for row in latest]
    return latest


def archive_coverage(leagues, days, rows, failures, blocked):
    """A missing archive partition does not prove an empty competition calendar."""
    result = []
    for league in leagues:
        count = sum(row["league_id"] == league for row in rows)
        failed = [item for item in failures if item["league_id"] == league]
        denied = next((item for item in blocked if item["league_id"] == league), None)
        covered_days = len({row["date"] for row in rows if row["league_id"] == league})
        if denied:
            status = "SOURCE_BLOCKED"
        elif failed:
            status = "PARTIAL" if count else "SOURCE_UNAVAILABLE"
        elif not count:
            status = "NO_VERIFIED_ARCHIVE_FIXTURES"
        elif covered_days < days:
            status = "PARTIAL_ARCHIVE_COVERAGE"
        else:
            status = "ARCHIVE_FIXTURES_AVAILABLE"
        result.append({"league_id": league, "status": status,
                       "archived_matches": count if not denied and not failed else (count if count else None),
                       "days_with_fixtures": covered_days, "requested_days": days,
                       "calendar_complete": False})
    return result


def build_daily(day: date, *, store_factory=R2ObjectStore) -> dict:
    today = datetime.now(ZoneInfo("Europe/Istanbul")).date()
    if day < date(2024, 7, 1) or (day - today).days > 14:
        raise ValueError("DAY_OUT_OF_WINDOW")
    season = _season(day)
    if season not in {"2024-2025", "2025-2026", "2026-2027"}:
        raise ValueError("SEASON_NOT_AVAILABLE")
    output = []
    failures = []
    blocked = []
    available = []
    store = store_factory()
    try:
        if store.bucket != BUCKET:
            raise ValueError("R2_BUCKET_MISMATCH")
        for league, name in {**LEAGUES, "tr.1": "Süper Lig"}.items():
            if reason := source_block(league, season):
                blocked.append({"league_id": league, "reason": reason})
                continue
            try:
                rows = read_day(store, league, season, day)
                if season < "2026-2027":
                    legacy = [row for row in read_legacy(store, league, season) if row["date"] == day.isoformat()]
                    rows = merge_archives(legacy, rows)
                available.append(league)
                for r in rows:
                    output.append({
                        "id": r["id"], "league_id": league, "league_name": name,
                        "home_team": r["home_team"], "away_team": r["away_team"],
                        "date": r["date"], "kickoff_time": None,
                        "status": "SOURCE_SCORE_REPORTED" if r["regulation"] is not None else "FIXTURE_ONLY",
                        "score": r["regulation"], "source": "R2 / OpenFootball",
                        "verification": r["verification"],
                    })
            except Exception:
                failures.append({"league_id": league, "reason": "R2_ARCHIVE_UNAVAILABLE"})
    finally:
        close = getattr(getattr(store, "client", None), "close", None)
        if callable(close):
            close()
    output.sort(key=lambda r: (r["league_id"], r["home_team"], r["away_team"]))
    return {"day": day.isoformat(), "season": season, "matches": output,
            "failures": failures,
            "blocked_leagues": blocked, "available_leagues": available,
            "coverage": archive_coverage([*LEAGUES, "tr.1"], 1, output, failures, blocked),
            "live_guaranteed": False, "kickoff_time_available": False}


@router.get("/archive/r2/daily-fixtures")
def daily_fixtures(day: date = Query(...)):
    now = time.monotonic()
    key = day.isoformat()
    with _LOCK:
        cached = _CACHE.get(key)
        if cached:
            stamp, saved = cached
            lifetime = TTL_SECONDS if saved["matches"] and not saved["failures"] else 30
            if now - stamp < lifetime:
                return saved
    try:
        result = build_daily(day)
    except ValueError as exc:
        if str(exc) in ("DAY_OUT_OF_WINDOW", "SEASON_NOT_AVAILABLE"):
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        raise HTTPException(status_code=503, detail="R2_DAILY_UNAVAILABLE") from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail="R2_DAILY_UNAVAILABLE") from exc
    if result["failures"] and not result["available_leagues"]:
        raise HTTPException(status_code=503, detail="ALL_R2_DAILY_SOURCES_UNAVAILABLE")
    with _LOCK:
        if len(_CACHE) >= 64 and key not in _CACHE:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[key] = (time.monotonic(), result)
    return result


# Bounded forward-looking browse for the lower bulletin. This does not change
# single-day archive semantics. League-specific browsing is cheap; all-league
# browsing is limited to one week to avoid sweeping the entire R2 archive.
UPCOMING_TTL_SECONDS = 900
_UPCOMING_CACHE: dict[tuple[str, int, str], tuple[float, dict]] = {}
DOMESTIC_LEAGUES = {**LEAGUES, "tr.1": "Süper Lig"}


def build_upcoming(day: date, *, league: str = "all", days: int = 7,
                   store_factory=R2ObjectStore) -> dict:
    today = datetime.now(ZoneInfo("Europe/Istanbul")).date()
    if (day < today or (day - today).days > 14 or days < 1 or days > 14
            or (day - today).days + days - 1 > 14):
        raise ValueError("DAY_OUT_OF_WINDOW")
    if league != "all" and league not in DOMESTIC_LEAGUES:
        raise ValueError("LEAGUE_NOT_SUPPORTED")
    if league == "all" and days > 7:
        raise ValueError("BROAD_WINDOW_TOO_LARGE")
    selected = DOMESTIC_LEAGUES if league == "all" else {league: DOMESTIC_LEAGUES[league]}
    rows: list[dict] = []
    failures: list[dict] = []
    blocked: list[dict] = []
    store = store_factory()
    try:
        if store.bucket != BUCKET:
            raise ValueError("R2_BUCKET_MISMATCH")
        for league_id, name in selected.items():
            for offset in range(days):
                scoped_day = day + timedelta(days=offset)
                season = _season(scoped_day)
                if season != "2026-2027":
                    raise ValueError("SEASON_NOT_AVAILABLE")
                if reason := source_block(league_id, season):
                    if not any(item["league_id"] == league_id for item in blocked):
                        blocked.append({"league_id": league_id, "reason": reason})
                    break
                try:
                    for item in read_day(store, league_id, season, scoped_day):
                        # Historical results remain source claims, not live results.
                        rows.append({
                            "id": item["id"], "league_id": league_id, "league_name": name,
                            "home_team": item["home_team"], "away_team": item["away_team"],
                            "date": item["date"], "kickoff_time": None,
                            "status": "SOURCE_SCORE_REPORTED" if item["regulation"] is not None else "FIXTURE_ONLY",
                            "score": item["regulation"], "source": "R2 / OpenFootball",
                            "verification": item["verification"],
                        })
                except Exception:
                    failures.append({"league_id": league_id, "day": scoped_day.isoformat(),
                                     "reason": "R2_ARCHIVE_UNAVAILABLE"})
    finally:
        close = getattr(getattr(store, "client", None), "close", None)
        if callable(close):
            close()
    rows.sort(key=lambda item: (item["date"], item["league_id"], item["home_team"], item["away_team"]))
    return {"day": day.isoformat(), "days": days, "matches": rows[:500],
            "failures": failures, "blocked_leagues": blocked,
            "coverage": archive_coverage(selected, days, rows, failures, blocked),
            "live_guaranteed": False, "kickoff_time_available": False}


@router.get("/archive/r2/upcoming-fixtures")
def upcoming_fixtures(day: date = Query(...), league: str = Query("all"),
                      days: int = Query(7, ge=1, le=14)):
    key = (day.isoformat(), days, league)
    now = time.monotonic()
    with _LOCK:
        cached = _UPCOMING_CACHE.get(key)
        if cached:
            saved = cached[1]
            complete = bool(saved["matches"]) and not saved["failures"] and all(
                item["status"] == "ARCHIVE_FIXTURES_AVAILABLE" for item in saved.get("coverage", []))
            if now - cached[0] < (UPCOMING_TTL_SECONDS if complete else 30):
                return saved
    try:
        result = build_upcoming(day, league=league, days=days)
    except ValueError as exc:
        if str(exc) in {"DAY_OUT_OF_WINDOW", "SEASON_NOT_AVAILABLE",
                        "LEAGUE_NOT_SUPPORTED", "BROAD_WINDOW_TOO_LARGE"}:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        raise HTTPException(status_code=503, detail="R2_UPCOMING_UNAVAILABLE") from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail="R2_UPCOMING_UNAVAILABLE") from exc
    if result["failures"] and not result["matches"] and not result["blocked_leagues"]:
        raise HTTPException(status_code=503, detail="ALL_R2_UPCOMING_SOURCES_UNAVAILABLE")
    with _LOCK:
        if len(_UPCOMING_CACHE) >= 40 and key not in _UPCOMING_CACHE:
            _UPCOMING_CACHE.pop(next(iter(_UPCOMING_CACHE)))
        _UPCOMING_CACHE[key] = (time.monotonic(), result)
    return result
