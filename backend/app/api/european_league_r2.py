"""Read verified daily European league partitions from the existing R2 bucket."""
from __future__ import annotations

from datetime import date
import json
import re

from fastapi import APIRouter, HTTPException, Query

from app.jobs.european_league_r2 import BUCKET, digest, prefix_for, source_for, source_versions
from app.storage.r2 import R2ObjectStore, parquet_rows

router = APIRouter(tags=["R2 European league archive"])


def read_season(store, source):
    prefix = prefix_for(source)
    manifest_prefix = f"{prefix}/manifests/"
    versions = {
        pin.revision: (rank, pin)
        for rank, pin in enumerate(source_versions(source.league, source.season))
    }
    snapshots = {}
    raw_hashes = {}
    score_evidence = set()
    for item in store.list_objects(manifest_prefix):
        raw = store.get_object(item.key)
        checksum = digest(raw)
        verify_metadata(store, item.key, len(raw), checksum)
        manifest = json.loads(raw)
        day = date.fromisoformat(manifest["date"])
        legacy = item.key == f"{manifest_prefix}{day}.json"
        sha = manifest["sha256"]
        if not re.fullmatch(r"[0-9a-f]{64}", sha):
            raise ValueError("INVALID_PARQUET_SHA")
        key = f"{prefix}/date={day}/slice={sha}.parquet"
        if legacy:
            key = f"{prefix}/date={day}/matches.parquet"
        elif item.key != f"{manifest_prefix}{day}/{checksum}.json" or manifest["snapshot_id"] != sha:
            raise ValueError("MANIFEST_SHA_MISMATCH")
        revision = manifest["revision"]
        if revision not in versions:
            raise ValueError("UNAPPROVED_SOURCE_REVISION")
        rank, pin = versions[revision]
        raw_sha = manifest["raw_sha256"]
        if (manifest["parquet_key"] != key
                or not date(int(source.season[:4]), 7, 1) <= day < date(int(source.season[-4:]), 7, 1)
                or manifest["league"] != source.league or manifest["season"] != source.season
                or manifest["source"] != pin.url or manifest["licence"] != pin.licence
                or manifest["licence_url"] != pin.licence_url
                or not re.fullmatch(r"[0-9a-f]{64}", raw_sha)):
            raise ValueError("MANIFEST_SCOPE_MISMATCH")
        if raw_hashes.setdefault(revision, raw_sha) != raw_sha:
            raise ValueError("SOURCE_REVISION_CONFLICT")

        payload = store.get_object(key)
        if len(payload) != manifest["size"] or digest(payload) != sha:
            raise ValueError("PARQUET_SHA_MISMATCH")
        verify_metadata(store, key, len(payload), sha)
        day_rows = parquet_rows(payload)
        rows_by_id = {row["id"]: row for row in day_rows}
        if (not day_rows or len(day_rows) != manifest["row_count"]
                or sum(row["regulation"] is not None for row in day_rows) != manifest["scores"]
                or len(rows_by_id) != len(day_rows)
                or any(row["date"] != day.isoformat() or row["league"] != source.league
                       or row["season"] != source.season or row["source_url"] != pin.url
                       or row["verification"] != "SOURCE_REPORTED" for row in day_rows)):
            raise ValueError("PARQUET_SCOPE_OR_ROW_COUNT_MISMATCH")
        snapshots.setdefault((rank, day), []).append(rows_by_id)
        score_evidence.update(row["id"] for row in day_rows if row["regulation"] is not None)

    latest_by_day = {}
    for (rank, day), versions_list in snapshots.items():
        # Trusted version selection: the version with the most source scores
        # wins for a given day, preventing backward data loss when older
        # source data is re-loaded later with incomplete score information.
        best_rows = max(
            versions_list,
            key=lambda rows: sum(r["regulation"] is not None for r in rows.values()),
        )
        if day not in latest_by_day or rank > latest_by_day[day][0]:
            latest_by_day[day] = (rank, best_rows)

    matches = {}
    # Process days from latest to earliest: a rescheduled match on a later
    # date supersedes the same match ID on an earlier date.
    for day in sorted(latest_by_day.keys(), reverse=True):
        rank, rows_by_id = latest_by_day[day]
        for match_id, row in rows_by_id.items():
            previous = matches.get(match_id)
            if previous is not None and previous[0] == rank and previous[1] != row:
                raise ValueError("SOURCE_REVISION_CONFLICT")
            if previous is None or previous[0] < rank:
                matches[match_id] = rank, row
    if any(match_id not in matches or matches[match_id][1]["regulation"] is None
           for match_id in score_evidence):
        raise ValueError("SOURCE_SCORE_REGRESSION")
    return [row for _, row in matches.values()]


def verify_metadata(store, key, size, checksum):
    info = store.head_object(key)
    if info is None or info.size != size or (info.metadata or {}).get("sha256") != checksum:
        raise ValueError("ARCHIVE_METADATA_MISMATCH")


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
