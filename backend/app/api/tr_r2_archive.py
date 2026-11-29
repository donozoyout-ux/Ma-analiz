"""Read-only Turkish Super Lig source archive from SHA-256 verified R2 indices."""
from __future__ import annotations

import hashlib
from fastapi import APIRouter, HTTPException, Query
from app.storage.r2 import R2ObjectStore, parquet_rows
from app.jobs.openfootball_tr_r2_index import SOURCES, key_for

router = APIRouter(tags=["R2 Turkish Super Lig archive"])


def read_turkish_season(store, season: str) -> list[dict]:
    if season not in SOURCES:
        raise ValueError("TR_UNSUPPORTED_SEASON")
    _, expected, expected_scored, _, _ = SOURCES[season]
    key = key_for(season)
    info = store.head_object(key)
    if info is None or not info.metadata:
        raise ValueError("TR_INDEX_NOT_FOUND")
    payload = store.get_object(key)
    sha = hashlib.sha256(payload).hexdigest()
    if (info.size != len(payload) or info.metadata.get("sha256") != sha
            or info.metadata.get("row-count") != str(expected)
            or info.metadata.get("archive-key") != key):
        raise ValueError("TR_INDEX_INTEGRITY_FAILED")
    rows = parquet_rows(payload)
    if (len(rows) != expected or len({r["id"] for r in rows}) != expected
            or sum(r["regulation"] is not None for r in rows) != expected_scored
            or any(r["season"] != season or r["league"] != "tr.1"
                or r["verification"] != "SOURCE_REPORTED_NOT_INDEPENDENTLY_VERIFIED"
                or r["status"] not in ("SOURCE_REPORTED", "FIXTURE_ONLY")
                or (r["regulation"] is None) != (r["status"] == "FIXTURE_ONLY")
                for r in rows)):
        raise ValueError("TR_INDEX_ROWS_INVALID")
    return rows


@router.get("/archive/r2/turkey")
def archived_turkey(
    season: str = Query("2024-2025"),
    team: str = Query("", max_length=80),
    page: int = Query(1, ge=1, le=30),
    page_size: int = Query(25, ge=1, le=100),
    scored_only: bool = Query(False),
):
    if season not in SOURCES:
        raise HTTPException(status_code=422, detail="TR_UNSUPPORTED_SEASON")
    try:
        store = R2ObjectStore()
        try:
            rows = read_turkish_season(store, season)
        finally:
            close = getattr(getattr(store, "client", None), "close", None)
            if callable(close):
                close()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="R2_TURKISH_ARCHIVE_NOT_VERIFIED") from exc
    needle = team.strip().casefold()
    if needle:
        rows = [r for r in rows if needle in r["home_team"].casefold()
                or needle in r["away_team"].casefold()]
    if scored_only:
        rows = [r for r in rows if r["regulation"] is not None]
    rows.sort(key=lambda r: (r["date"], r["id"]), reverse=True)
    offset = (page - 1) * page_size
    return {
        "league": "tr.1", "season": season, "source": "R2",
        "source_verification": "SOURCE_REPORTED_NOT_INDEPENDENTLY_VERIFIED",
        "score_coverage": "PARTIAL_SOURCE_ONLY" if season == "2025-2026" else "SOURCE_REPORTED",
        "total": len(rows), "page": page, "page_size": page_size,
        "scored_only": scored_only,
        "matches": rows[offset:offset + page_size],
    }
