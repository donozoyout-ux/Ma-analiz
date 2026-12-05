"""Read verified daily European league partitions from the existing R2 bucket."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime, timedelta
import json
import re
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query

from app.jobs.archive_inventory import merge_archives, read_legacy
from app.jobs.european_league_r2 import BUCKET, digest, prefix_for, source_block, source_for, source_versions
from app.storage.r2 import R2ObjectStore, parquet_rows, same_list_receipt

router = APIRouter(tags=["R2 European league archive"])


def observed_at(*objects):
    times = [obj.last_modified for obj in objects]
    if not times or any(not isinstance(ts, datetime) or ts.utcoffset() is None for ts in times):
        return None
    return max(stamp + timedelta(seconds=obj.timestamp_resolution_seconds) for stamp, obj in zip(times, objects))


def archive_receipt(pin, manifest, manifest_info, parquet_info):
    stamp = observed_at(manifest_info, parquet_info)
    return {
        "manifest_key": manifest_info.key, "manifest_sha256": manifest_info.metadata["sha256"],
        "parquet_key": parquet_info.key, "parquet_sha256": manifest["sha256"],
        "raw_sha256": manifest["raw_sha256"], "revision": pin.revision,
        "source_url": pin.url, "licence": pin.licence, "licence_url": pin.licence_url,
        "observed_at": stamp.isoformat() if stamp else None,
    }


def read_season(store, source, *, expected_raw_sha=None, with_observation=False,
                with_receipt=False, before=None, manifest_items=None, parallel=1):
    prefix = prefix_for(source)
    manifest_prefix = f"{prefix}/manifests/"
    versions = {
        pin.revision: (rank, pin)
        for rank, pin in enumerate(source_versions(source.league, source.season))
    }
    snapshots = {}
    observation_times = {}
    receipts = {}
    raw_hashes = {}
    score_evidence = {}
    manifests = store.list_objects(manifest_prefix) if manifest_items is None else manifest_items
    if before is not None:
        manifests = [item for item in manifests if date.fromisoformat(item.key[len(manifest_prefix):][:10]) < before]
    def read(item):
        raw, manifest_info = verified_object(store, item.key, listed=item, limit=64 * 1024)
        checksum = manifest_info.metadata["sha256"]
        manifest = json.loads(raw)
        day = date.fromisoformat(manifest["date"])
        if day != date.fromisoformat(item.key[len(manifest_prefix):][:10]):
            raise ValueError("UNEXPECTED_MANIFEST_DAY")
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
        payload, parquet_info = verified_object(store, key, expected_sha=sha)
        if len(payload) != manifest["size"]:
            raise ValueError("PARQUET_SHA_MISMATCH")
        day_rows = parquet_rows(payload)
        rows_by_id = {row["id"]: row for row in day_rows}
        if (not day_rows or len(day_rows) != manifest["row_count"]
                or sum(row["regulation"] is not None for row in day_rows) != manifest["scores"]
                or len(rows_by_id) != len(day_rows)
                or any(row["date"] != day.isoformat() or row["league"] != source.league
                       or row["season"] != source.season or row["source_url"] != pin.url
                       or row["verification"] != "SOURCE_REPORTED" for row in day_rows)):
            raise ValueError("PARQUET_SCOPE_OR_ROW_COUNT_MISMATCH")
        return rank, day, pin, manifest, manifest_info, parquet_info, rows_by_id

    if parallel > 1 and len(manifests) > 1:
        with ThreadPoolExecutor(max_workers=parallel) as pool:
            partitions = list(pool.map(read, manifests))
    else:
        partitions = map(read, manifests)
    for rank, day, pin, manifest, manifest_info, parquet_info, rows_by_id in partitions:
        revision, raw_sha = pin.revision, manifest["raw_sha256"]
        if raw_hashes.setdefault(revision, raw_sha) != raw_sha:
            raise ValueError("SOURCE_REVISION_CONFLICT")
        if revision == source.revision and expected_raw_sha is not None and raw_sha != expected_raw_sha:
            raise ValueError("PINNED_SOURCE_SHA_MISMATCH")

        if snapshots.setdefault((rank, day), rows_by_id) != rows_by_id:
            raise ValueError("SOURCE_REVISION_CONFLICT")
        if with_observation or with_receipt:
            stamp = observed_at(manifest_info, parquet_info)
            previous_stamp = observation_times.get((rank, day))
            if stamp is not None and (previous_stamp is None or stamp < previous_stamp):
                observation_times[rank, day] = stamp
            if with_receipt:
                receipts.setdefault((rank, day), []).append(archive_receipt(pin, manifest, manifest_info, parquet_info))
        for row in rows_by_id.values():
            if row["regulation"] is not None:
                score = tuple(row["regulation"])
                if score_evidence.setdefault(row["id"], score) != score:
                    raise ValueError("SOURCE_SCORE_CONFLICT")

    latest_by_day = {}
    for (rank, day), rows_by_id in snapshots.items():
        if day not in latest_by_day or rank > latest_by_day[day][0]:
            latest_by_day[day] = (rank, rows_by_id)

    matches = {}
    for rank, rows_by_id in latest_by_day.values():
        for match_id, row in rows_by_id.items():
            previous = matches.get(match_id)
            if previous is not None and previous[0] == rank and previous[1] != row:
                raise ValueError("SOURCE_REVISION_CONFLICT")
            if previous is None or previous[0] < rank:
                matches[match_id] = rank, row
    if any(match_id not in matches or matches[match_id][1]["regulation"] is None
           for match_id in score_evidence):
        raise ValueError("SOURCE_SCORE_REGRESSION")
    output = []
    for rank, row in matches.values():
        key = (rank, date.fromisoformat(row["date"]))
        if with_observation:
            row = {**row, "observed_at": observation_times.get(key)}
        if with_receipt:
            proof = min(receipts[key], key=lambda r: (
                r["observed_at"] is None, r["observed_at"] or "", r["manifest_key"]))
            row = {**row, "archive_receipt": proof}
        output.append(row)
    return output


def verified_object(store, key, *, expected_sha=None, listed=None, limit=4 * 1024 * 1024):
    with_info = hasattr(store, "get_object_with_info")
    if with_info:
        body, info = store.get_object_with_info(key, limit)
    else:
        body = store.get_object(key)
        if len(body) > limit:
            raise ValueError("ARCHIVE_BYTE_BUDGET")
    checksum = digest(body)
    if expected_sha is not None and checksum != expected_sha:
        raise ValueError("PARQUET_SHA_MISMATCH")
    if with_info:
        if info.size != len(body) or (info.metadata or {}).get("sha256") != checksum:
            raise ValueError("ARCHIVE_METADATA_MISMATCH")
    else:
        info = verify_metadata(store, key, len(body), checksum)
    if listed is not None:
        if not same_list_receipt(listed, info):
            raise ValueError("ARCHIVE_LIST_RECEIPT_CHANGED")
        if listed.last_modified is not None and listed.last_modified.microsecond:
            info = replace(info, last_modified=listed.last_modified, timestamp_resolution_seconds=0)
    return body, info


def verify_metadata(store, key, size, checksum):
    info = store.head_object(key)
    if info is None or info.size != size or (info.metadata or {}).get("sha256") != checksum:
        raise ValueError("ARCHIVE_METADATA_MISMATCH")
    return info


@router.get("/archive/r2/european-leagues")
def archived_european_leagues(
    league: str, season: str, team: str = Query("", max_length=80),
    page: int = Query(1, ge=1, le=30), page_size: int = Query(25, ge=1, le=100),
    scored_only: bool = False,
    score_status: str = Query("all", pattern="^(all|scored|unscored)$"),
):
    try:
        blocked = source_block(league, season)
        if blocked:
            return {"season": season, "league": league, "source": "R2", "published": False,
                    "availability": blocked, "total": 0, "page": page, "page_size": page_size,
                    "matches": []}
        source = source_for(league, season)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="UNSUPPORTED_SCOPE") from exc
    try:
        store = R2ObjectStore()
        try:
            if store.bucket != BUCKET:
                raise ValueError("BUCKET_MISMATCH")
            rows = merge_archives(read_legacy(store, league, season), read_season(store, source))
        finally:
            close = getattr(getattr(store, "client", None), "close", None)
            if callable(close):
                close()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="R2_EUROPEAN_ARCHIVE_UNAVAILABLE") from exc

    needle = team.strip().casefold()
    if scored_only:
        score_status = "scored"
    filtered = [row for row in rows if (score_status == "all" or (row["regulation"] is not None) == (score_status == "scored"))
                and (needle in row["home_team"].casefold() or needle in row["away_team"].casefold())]
    today = datetime.now(ZoneInfo("Europe/Istanbul")).date().isoformat()
    filtered.sort(key=lambda row: (row["date"], row["id"]), reverse=True)
    offset = (page - 1) * page_size
    fields = ("id", "date", "home_team", "away_team", "round", "status", "regulation", "verification")
    return {"season": season, "league": league, "source": "R2", "published": bool(rows),
            "total": len(filtered), "page": page, "page_size": page_size,
            "matches": [{**{field: row[field] for field in fields},
                         "archive_status": ("SOURCE_SCORE_REPORTED" if row["regulation"] is not None else
                                            "FUTURE_FIXTURE" if row["date"] > today else "NO_SOURCE_SCORE")}
                        for row in filtered[offset:offset + page_size]]}
