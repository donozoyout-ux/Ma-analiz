"""Audit R2 and plan one or more bounded, immutable league archive batches."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from app.api.european_league_r2 import read_season
from app.jobs.archive_inventory import match_key, merge_archives, read_legacy
from app.jobs.es_en_season_r2 import _name
from app.jobs.european_league_r2 import (
    BUCKET, LEAGUES, SEASONS, DownloadBudget, build_day, canonical, digest, download,
    prefix_for, publish_day, read_source, source_block, source_for,
)
from app.storage.r2 import R2NotConfigured, R2ObjectStore, parquet_rows

MAX_DAYS = 7
MAX_MATCHES = 70
MAX_BYTES = 4 * 1024 * 1024
PILOTS = {"fr.1": ("2025-05-17", 9), "it.1": ("2025-05-25", 6), "be.1": ("2025-05-29", 1)}


def match_status(row, as_of):
    if row["regulation"] is not None:
        return "SOURCE_SCORE_REPORTED"
    return "FUTURE_FIXTURE" if row["date"] > as_of.isoformat() else "NO_SOURCE_SCORE"


def by_day(rows):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["date"]].append(row)
    return grouped


def scheduling_key(row, league):
    pair = match_key(row)[1:]
    # Turkish legacy index has no round field. Treat a repeated pair as ambiguous.
    return pair if league == "tr.1" else (*pair, _name(row["round"]))


def read_inventory(store, source, expected_raw_sha):
    daily = read_season(store, source, expected_raw_sha=expected_raw_sha)
    legacy = read_legacy(store, source.league, source.season)
    return merge_archives(legacy, daily)


def verify_pilot(store, source, rows, archived):
    day, expected = PILOTS[source.league]
    observed = {match_key(row): row["regulation"] for row in archived if row["date"] == day}
    wanted = {match_key(row): row["regulation"] for row in rows if row["date"] == day}
    prefix = f"{prefix_for(source)}/manifests/{day}/"
    receipts = store.list_objects(prefix)
    manifests = [json.loads(store.get_object(item.key)) for item in receipts]
    good = observed == wanted and len(wanted) == expected and all(v is not None for v in wanted.values())
    return {"date": day, "expected": expected, "rows": len(observed),
            "scores": sum(score is not None for score in observed.values()),
            "manifest_keys": [item.key for item in receipts],
            "parquet_sha256": [manifest["sha256"] for manifest in manifests],
            "parquet_keys": [manifest["parquet_key"] for manifest in manifests],
            "status": "VERIFIED" if good and receipts else "PILOT_MISSING_OR_CONFLICT"}


def group_batches(planned, max_matches):
    batches = []
    for manifest, payload in planned:
        count = manifest["row_count"]
        size = len(payload) + len(canonical(manifest))
        if count > max_matches or size > MAX_BYTES:
            raise ValueError("DAY_EXCEEDS_BATCH_QUOTA")
        if (not batches or len(batches[-1]["dates"]) == MAX_DAYS
                or batches[-1]["matches"] + count > max_matches
                or batches[-1]["bytes"] + size > MAX_BYTES):
            batches.append({"dates": [], "matches": 0, "bytes": 0})
        item = batches[-1]
        item["dates"].append(manifest["date"])
        item["matches"] += count
        item["bytes"] += size
    return batches


def plan_scope(league, season, raw, store, *, start, end, max_matches, as_of):
    source = source_for(league, season)
    report, rows = read_source(source, raw)
    report.update(revision=source.revision, licence_url=source.licence_url, odds="NOT_AVAILABLE",
                  match_status_counts=dict(Counter(match_status(r, as_of) for r in rows)),
                  verified_r2=None, missing_r2=None, uploaded=0, failed=0)
    archived = None
    audit_status = "R2_NOT_CONFIGURED"
    if store is not None:
        try:
            archived = read_inventory(store, source, report["raw_sha256"])
            audit_status = "VERIFIED"
            if season == "2024-2025" and league in PILOTS:
                report["pilot"] = verify_pilot(store, source, rows, archived)
        except Exception as exc:
            audit_status = "R2_AUDIT_FAILED"
            report["audit_error"] = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
    report["inventory"] = audit_status

    selected = by_day(row for row in rows if (start is None or row["date"] >= start.isoformat())
                      and (end is None or row["date"] <= end.isoformat()))
    archive_days = by_day(archived or [])
    archived_by_key = {match_key(r): r["regulation"] for r in archived or []}
    known_fixtures = {scheduling_key(row, league) for row in archived or []}
    if archived is not None:
        report["verified_r2"] = len(archived)
        report["verified_r2_scores"] = sum(r["regulation"] is not None for r in archived)
        report["missing_r2"] = sum(match_key(r) not in archived_by_key for r in rows)
        report["missing_r2_source_scores"] = sum(
            r["regulation"] is not None and archived_by_key.get(match_key(r)) is None for r in rows)
    planned, approved, conflicts, skipped = [], [], [], 0
    for day, day_rows in sorted(selected.items()):
        present = {match_key(r): r["regulation"] for r in archive_days[day]}
        desired = {match_key(r): r["regulation"] for r in day_rows}
        if present and present == desired:
            skipped += len(day_rows)
        elif present or any(scheduling_key(row, league) in known_fixtures for row in day_rows):
            conflicts.append({"date": day, "status": "BLOCKED_EXISTING_ARCHIVE", "rows": len(day_rows)})
            continue
        else:
            planned.append(build_day(source, report["raw_sha256"], date.fromisoformat(day), day_rows))
        # Make approval stable across retries when the exact snapshot is already present.
        approved.append({"date": day, "rows": len(day_rows), "sha256": digest(canonical(day_rows))})

    reports = group_batches(planned, max_matches)
    approval = None
    if (audit_status == "VERIFIED" and report.get("pilot", {}).get("status", "VERIFIED") == "VERIFIED"
            and not conflicts and approved and start is not None and end is not None
            and len(approved) <= MAX_DAYS and sum(day["rows"] for day in approved) <= max_matches
            and len(reports) <= 1):
        scope = [league, season, start.isoformat(), end.isoformat(), max_matches,
                 source.revision, report["raw_sha256"], approved]
        approval = "APPROVE_R2_BATCH:" + digest(canonical(scope))
    report.update(skipped=skipped, blocked=conflicts, batches=reports,
                  estimated_parquet=len(planned), estimated_manifests=len(planned),
                  estimates_provisional=archived is None, approval=approval)
    return report, planned


def run(*, league=None, season=None, start=None, end=None, max_matches=MAX_MATCHES,
        approval=None, store=None, fetcher=None, as_of=None):
    if not 1 <= max_matches <= MAX_MATCHES or (start is None) != (end is None):
        raise ValueError("INVALID_BATCH_QUOTA_OR_DATES")
    if start is not None and (start > end or not league or not season
                              or not date(int(season[:4]), 7, 1) <= start <= end
                              < date(int(season[-4:]), 7, 1)):
        raise ValueError("INVALID_BATCH_DATE_SCOPE")
    if approval is not None and (store is None or not all((league, season, start, end, approval))):
        raise ValueError("LIVE_REQUIRES_EXACT_SCOPE_AND_R2")
    if store is not None and store.bucket != BUCKET:
        raise ValueError("R2_BUCKET_MISMATCH")

    reports = []
    as_of = as_of or datetime.now(ZoneInfo("Europe/Istanbul")).date()
    budget = DownloadBudget(remaining_attempts=len(SEASONS) * len(LEAGUES))
    with httpx.Client(trust_env=False) as client:
        for name in ((league,) if league else LEAGUES):
            for year in ((season,) if season else SEASONS):
                if blocked := source_block(name, year):
                    reports.append({"league": name, "season": year, "status": blocked,
                                    "fixtures": None, "scores": None, "verified_r2": None,
                                    "missing_r2": None, "undated": None, "odds": "NOT_AVAILABLE",
                                    "estimated_parquet": 0, "estimated_manifests": 0, "batches": []})
                    continue
                source = source_for(name, year)
                try:
                    raw = fetcher(source) if fetcher else download(source, client, budget)
                    report, planned = plan_scope(name, year, raw, store, start=start, end=end,
                                                 max_matches=max_matches, as_of=as_of)
                except (ValueError, httpx.HTTPError) as exc:
                    reports.append({"league": name, "season": year, "status": "SOURCE_OR_PLAN_FAILED",
                                    "error": str(exc), "source": source.url, "revision": source.revision})
                    continue
                reports.append(report)
                if approval is not None:
                    if approval != report["approval"]:
                        raise ValueError("BATCH_APPROVAL_MISMATCH")
                    for manifest, payload in planned:
                        try:
                            publish_day(store, manifest, payload)
                            actual = read_inventory(store, source, report["raw_sha256"])
                            observed = [r for r in actual if r["date"] == manifest["date"]]
                            if sorted(observed, key=lambda row: row["id"]) != parquet_rows(payload):
                                raise ValueError("BATCH_API_READBACK_MISMATCH")
                            report["uploaded"] += manifest["row_count"]
                        except Exception as exc:
                            report["failed"] = manifest["row_count"]
                            report["failed_date"] = manifest["date"]
                            report["failure"] = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
                            break
    if approval is not None and (len(reports) != 1 or reports[0].get("approval") != approval):
        raise ValueError("BATCH_APPROVAL_MISMATCH")
    return {"status": "BATCH_EXECUTED" if approval else "DRY_RUN", "as_of": as_of.isoformat(),
            "r2": "READ_ONLY" if store is not None and approval is None else
                  "NOT_ACCESSED" if store is None else "APPROVED_BATCH",
            "reports": reports}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--league", choices=LEAGUES)
    parser.add_argument("--season", choices=SEASONS)
    parser.add_argument("--start", type=date.fromisoformat)
    parser.add_argument("--end", type=date.fromisoformat)
    parser.add_argument("--as-of", type=date.fromisoformat)
    parser.add_argument("--max-matches", type=int, default=MAX_MATCHES)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--require-r2", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    store = None
    try:
        try:
            store = R2ObjectStore()
        except R2NotConfigured:
            if args.live or args.require_r2:
                raise
        approval = os.environ.get("R2_BATCH_APPROVAL", "") if args.live else None
        report = run(league=args.league, season=args.season, start=args.start, end=args.end,
                     max_matches=args.max_matches, as_of=args.as_of, approval=approval, store=store)
    finally:
        if store is not None:
            store.client.close()
    output = json.dumps(report, indent=2, ensure_ascii=True)
    if args.output:
        args.output.write_text(output + "\n", encoding="utf-8")
    else:
        print(output)
    if any(row.get("failed") or row.get("status") == "SOURCE_OR_PLAN_FAILED"
           or row.get("inventory") == "R2_AUDIT_FAILED"
           or row.get("pilot", {}).get("status") == "PILOT_MISSING_OR_CONFLICT"
           for row in report["reports"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
