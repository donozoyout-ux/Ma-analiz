"""Read verified daily European league partitions from the existing R2 bucket."""
from __future__ import annotations

from datetime import date, datetime, timezone
import json
import re

from fastapi import APIRouter, HTTPException, Query

from app.jobs.european_league_r2 import BUCKET, digest, prefix_for, source_for
from app.storage.r2 import R2ObjectStore, parquet_rows

router = APIRouter(tags=["R2 European league archive"])


def read_season(store, source):
    prefix = prefix_for(source)
    manifest_prefix = f"{prefix}/manifests/"
    latest_by_day = {}
    for item in store.list_objects(manifest_prefix):
        raw = store.get_object(item.key)
        checksum = digest(raw)
        manifest = json.loads(raw)
        day = date.fromisoformat(manifest["date"])
        legacy = item.key == f"{manifest_prefix}{day}.json"
        sha = manifest["sha256"]
        if not re.fullmatch(r"[0-9a-f]{64}", sha):
            raise ValueError("INVALID_PARQUET_SHA")
        key = f"{prefix}/date={day}/slice={sha}.parquet"
        if legacy:
            info = store.head_object(item.key)
            if info is None or info.size != len(raw) or (info.metadata or {}).get("sha256") != checksum:
                raise ValueError("MANIFEST_SHA_MISMATCH")
            key = f"{prefix}/date={day}/matches.parquet"
        elif item.key != f"{manifest_prefix}{day}/{checksum}.json" or manifest["snapshot_id"] != sha:
            raise ValueError("MANIFEST_SHA_MISMATCH")
        revision = manifest["revision"]
        if (not re.fullmatch(r"[0-9a-f]{40}", revision)
                or manifest["parquet_key"] != key
                or not date(int(source.season[:4]), 7, 1) <= day < date(int(source.season[-4:]), 7, 1)
                or manifest["league"] != source.league or manifest["season"] != source.season
                or manifest["source"] != source.url.replace(source.revision, revision)
                or manifest["licence"] != source.licence
                or manifest["licence_url"] != source.licence_url.replace(source.revision, revision)):
            raise ValueError("MANIFEST_SCOPE_MISMATCH")
        rank = (not legacy, item.last_modified or datetime.min.replace(tzinfo=timezone.utc),
                manifest["scores"], day, item.key)
        if day not in latest_by_day or rank > latest_by_day[day][0]:
            latest_by_day[day] = rank, manifest

    rows_by_id = {}
    for _, manifest in sorted(latest_by_day.values(), key=lambda version: version[0]):
        payload = store.get_object(manifest["parquet_key"])
        if len(payload) != manifest["size"] or digest(payload) != manifest["sha256"]:
            raise ValueError("PARQUET_SHA_MISMATCH")
        day_rows = parquet_rows(payload)
        if (not day_rows or len(day_rows) != manifest["row_count"]
                or sum(row["regulation"] is not None for row in day_rows) != manifest["scores"]
                or len({row["id"] for row in day_rows}) != len(day_rows)
                or any(row["date"] != manifest["date"] or row["league"] != source.league
                       or row["season"] != source.season or row["source_url"] != manifest["source"]
                       or row["verification"] != "SOURCE_REPORTED"
                       for row in day_rows)):
            raise ValueError("PARQUET_SCOPE_OR_ROW_COUNT_MISMATCH")
        # Source match IDs are stable across date changes within a league and season.
        for row in day_rows:
            rows_by_id[row["id"]] = row
    return list(rows_by_id.values())


@router.get("/archive/r2/european-leagues")
def archived_european_leagues(
    league: str, season: str, team: str = Query("", max_length=80),
    page: int = Query(1, ge=1, le=30), page_size: int = Query(25, ge=1, le=100),
):
    try:
        source = source_for(league, season)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="UNSUPPORTED_SCOPE") from exc
    try:
        store = R2ObjectStore()
        try:
            if store.bucket != BUCKET:
                raise ValueError("BUCKET_MISMATCH")
            rows = read_season(store, source)
        finally:
            close = getattr(getattr(store, "client", None), "close", None)
            if callable(close):
                close()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="R2_EUROPEAN_ARCHIVE_UNAVAILABLE") from exc

    needle = team.strip().casefold()
    filtered = [row for row in rows if needle in row["home_team"].casefold()
                or needle in row["away_team"].casefold()]
    filtered.sort(key=lambda row: (row["date"], row["id"]), reverse=True)
    offset = (page - 1) * page_size
    fields = ("id", "date", "home_team", "away_team", "round", "status", "regulation", "verification")
    return {"season": season, "league": league, "source": "R2", "published": bool(rows),
            "total": len(filtered), "page": page, "page_size": page_size,
            "matches": [{field: row[field] for field in fields}
                        for row in filtered[offset:offset + page_size]]}
