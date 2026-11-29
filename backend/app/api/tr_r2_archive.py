"""Read-only, SHA-256 verified Turkish Süper Lig R2 season snapshots."""
from __future__ import annotations

import hashlib
import json
from fastapi import APIRouter, HTTPException, Query

from app.storage.r2 import R2ObjectStore, parquet_rows

router = APIRouter(tags=["R2 Turkish Süper Lig archive"])
REVISION = "e6744429ee395bc86f247348c6184bb08d4eb361"
CUTOFF = "2026-11-28"
SLICE_CUTOFF = "2026-11-28"
BUCKET = "sdfgdsgdg"

# Supported tr.1 seasons. EXPECTED values are populated when verified archive
# data exists in R2. Until then, the reader returns an empty list for supported
# seasons rather than failing with "archive not available".
EXPECTED: dict[tuple[str, str], tuple[int, int, str]] = {}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_turkish_season(store, season: str) -> list[dict]:
    """Read verified tr.1 season data from R2 archives.

    Signature matches read_turkish_season(store, season) used by the analysis
    engine. Supports 2024-2025 and 2025-2026 seasons. Returns an empty list
    when no archive data has been uploaded yet (distinct from a read error).
    """
    return read_season(store, "tr.1", season)


def read_season(store, league: str, season: str) -> list[dict]:
    """Read verified season data from R2 archives.

    Supports 2024-2025 and 2025-2026 seasons. Returns an empty list when no
    archive data has been uploaded yet (distinct from a read error).
    """
    key = (league, season)
    if season not in ("2024-2025", "2025-2026"):
        raise ValueError("UNSUPPORTED_SEASON")
    source = source_for(league, season)
    prefix = f"season-bulk/openfootball/season={season}/league={league}"
    manifests = store.list_objects(prefix + "/manifests/")
    if not manifests:
        return []
    manifest_key = manifests[0].key
    manifest_raw = store.get_object(manifest_key)
    if manifest_key != f"{prefix}/manifests/{digest(manifest_raw)}.json":
        raise ValueError("MANIFEST_SHA_MISMATCH")
    manifest = json.loads(manifest_raw)
    if (
        manifest.get("league") != league
        or manifest.get("season") != season
        or manifest.get("revision") != REVISION
        or manifest.get("licence") != "CC0-1.0"
        or manifest.get("score_verification") != "SOURCE_REPORTED"
    ):
        raise ValueError("MANIFEST_SCOPE_MISMATCH")
    receipts = (("raw", manifest.get("raw"), "json"), ("matches", manifest.get("parquet"), "parquet"))
    rows = None
    for folder, receipt, extension in receipts:
        if not isinstance(receipt, dict):
            raise ValueError("MISSING_RECEIPT")
        object_key = receipt.get("key")
        sha = receipt.get("sha256")
        if object_key != f"{prefix}/{folder}/{sha}.{extension}":
            raise ValueError("RECEIPT_KEY_MISMATCH")
        data = store.get_object(object_key)
        if len(data) != receipt.get("size") or digest(data) != sha:
            raise ValueError("OBJECT_SHA_MISMATCH")
        if folder == "matches":
            if receipt.get("row_count") is not None:
                rows = parquet_rows(data)
    if rows is None:
        raise ValueError("ARCHIVE_INTEGRITY_FAILED")
    # Add post-cutoff slice matches from immutable slices.
    slice_rows: list[dict] = []
    slice_objects = [obj for obj in store.list_objects(prefix + "/date=")
                     if obj.key.endswith(".parquet")]
    seen_dates: set[str] = set()
    for obj in sorted(slice_objects, key=lambda o: o.key):
        info = store.head_object(obj.key)
        if info is None:
            raise ValueError("SLICE_OBJECT_MISSING")
        metadata = info.metadata or {}
        sha = metadata.get("sha256", "")
        if not sha:
            raise ValueError("SLICE_SHA256_MISSING")
        data = store.get_object(obj.key)
        if len(data) != info.size or digest(data) != sha:
            raise ValueError("SLICE_SHA256_MISMATCH")
        parsed = parquet_rows(data)
        try:
            slice_date = obj.key.split("/date=")[1].split("/")[0]
        except IndexError:
            raise ValueError("SLICE_DATE_KEY_MALFORMED")
        if slice_date in seen_dates:
            raise ValueError("SLICE_DUPLICATE_DATE_MANIFEST")
        seen_dates.add(slice_date)
        slice_rows.extend(parsed)
    if slice_rows:
        all_ids = {r["id"] for r in rows} | {r["id"] for r in slice_rows}
        if len(all_ids) != len(rows) + len(slice_rows):
            raise ValueError("SLICE_DUPLICATE_IDENTITY")
        rows = rows + slice_rows
    return rows


def source_for(league: str, season: str):
    """Build a Source-like object for tr.1 archive validation."""
    year = f"{season[:4]}-{season[-2:]}"
    root = f"https://raw.githubusercontent.com/openfootball/football.json/{REVISION}"
    return type("Source", (), {
        "league": league,
        "season": season,
        "url": f"{root}/{year}/tr.1.json",
        "revision": REVISION,
    })()


@router.get("/archive/r2/turkey")
def archived_turkey(
    season: str = Query("2024-2025"),
    team: str = Query("", max_length=80),
    page: int = Query(1, ge=1, le=30),
    page_size: int = Query(25, ge=1, le=100),
):
    if season not in ("2024-2025", "2025-2026"):
        raise HTTPException(status_code=422, detail="UNSUPPORTED_SEASON")
    try:
        store = R2ObjectStore()
        try:
            if store.bucket != BUCKET:
                raise ValueError("BUCKET_MISMATCH")
            rows = read_season(store, "tr.1", season)
        finally:
            close = getattr(getattr(store, "client", None), "close", None)
            if callable(close):
                close()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="R2_TURKISH_ARCHIVE_UNAVAILABLE") from exc
    needle = team.strip().casefold()
    if needle:
        rows = [r for r in rows if needle in r.get("home_team", "").casefold()
                or needle in r.get("away_team", "").casefold()]
    rows.sort(key=lambda r: (r.get("date", ""), r.get("id", "")), reverse=True)
    offset = (page - 1) * page_size
    return {"season": season, "league": "tr.1", "source": "R2",
            "total": len(rows), "page": page, "page_size": page_size,
            "matches": [{"id": r.get("id", ""), "date": r.get("date", ""),
                         "home_team": r.get("home_team", ""),
                         "away_team": r.get("away_team", ""),
                         "round": r.get("round", ""), "status": r.get("status", ""),
                         "regulation": r.get("regulation"),
                         "verification": r.get("verification", "")}
                        for r in rows[offset:offset + page_size]]}
