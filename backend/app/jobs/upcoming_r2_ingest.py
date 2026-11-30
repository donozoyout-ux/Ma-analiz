"""Bounded, verified seven-league upcoming-fixture archival into Cloudflare R2.

Default: read approved pinned OpenFootball sources and plan only. Live mode
requires --live and explicit operator approval matching the canonical plan.
Never touches SQL, odds or an unapproved Turkish 2026-27 source.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, timedelta, datetime
from zoneinfo import ZoneInfo
from functools import partial
import json

import httpx

from app.core.config import get_settings
from app.api.r2_daily_bulletin import read_day
from app.jobs.european_league_r2 import (
    BUCKET, LEAGUES, build_day, digest, canonical, download,
    publish_day, read_source, source_block, source_for, DownloadBudget,
)
from app.storage.r2 import R2ObjectStore

MAX_DAYS = 14
SEASON = "2026-2027"


def plan(start: date, *, days: int = MAX_DAYS, fetcher=None) -> dict:
    if not 1 <= days <= MAX_DAYS:
        raise ValueError("INVALID_WINDOW")
    # No historical sweeping. Operators may choose an exact date for a
    # replay, but it must be within today's bounded 14-day horizon.
    today = datetime.now(ZoneInfo("Europe/Istanbul")).date()
    if start < today or (start - today).days + days > MAX_DAYS:
        raise ValueError("OUTSIDE_UPCOMING_WINDOW")
    end = start + timedelta(days=days - 1)
    if not date(2026, 7, 1) <= start <= end <= date(2027, 6, 30):
        raise ValueError("SEASON_OUT_OF_SCOPE")

    prepared = []
    coverage = []
    blocked = []
    failures = []
    with httpx.Client(trust_env=False) as client:
        budget = DownloadBudget(remaining_attempts=len(LEAGUES),
                                remaining_bytes=14 * 1024 * 1024)
        fetch = fetcher or partial(download, client=client, budget=budget)
        for league in LEAGUES:
            if reason := source_block(league, SEASON):
                blocked.append({"league": league, "reason": reason})
                continue
            source = source_for(league, SEASON)
            try:
                report, rows = read_source(source, fetch(source))
            except Exception:
                failures.append({"league": league, "reason": "PINNED_SOURCE_NOT_VERIFIED"})
                continue
            by_day = Counter(row["date"] for row in rows
                             if start.isoformat() <= row["date"] <= end.isoformat())
            coverage.append({"league": league, "fixture_dates": len(by_day),
                             "fixtures": sum(by_day.values())})
            for day_text in sorted(by_day):
                manifest, payload = build_day(source, report["raw_sha256"],
                                              date.fromisoformat(day_text), rows)
                if manifest["row_count"] != by_day[day_text]:
                    raise ValueError("DAY_COUNT_MISMATCH")
                prepared.append((manifest, payload))
    if failures:
        # Do not allow a partial batch to look like a successful collection.
        status = "SOURCE_VERIFICATION_BLOCKED"
    elif not prepared:
        status = "NO_APPROVED_SOURCE_FIXTURES_IN_WINDOW"
    else:
        status = "DRY_RUN_VALIDATED"
    receipts = [{"league": m["league"], "date": m["date"],
                 "rows": m["row_count"], "scores": m["scores"],
                 "sha256": m["sha256"]} for m, _ in prepared]
    approval = "APPROVE_UPCOMING_R2:" + digest(canonical({
        "start": start.isoformat(), "end": end.isoformat(),
        "receipts": receipts}))
    return {"status": status, "start": start.isoformat(), "end": end.isoformat(),
            "coverage": coverage, "blocked": blocked, "failures": failures,
            "prepared": prepared, "receipts": receipts,
            "approval_token": approval, "postgresql": "NOT_USED"}


def execute(dry: dict, *, approval: str, store_factory=R2ObjectStore) -> dict:
    if dry["status"] != "DRY_RUN_VALIDATED":
        raise ValueError("UNVERIFIED_BATCH")
    if approval != dry["approval_token"]:
        raise ValueError("APPROVAL_MISMATCH")
    if get_settings().r2_bucket != BUCKET:
        raise ValueError("R2_BUCKET_MISMATCH")
    store = store_factory()
    existing = []
    try:
        if store.bucket != BUCKET:
            raise ValueError("R2_BUCKET_MISMATCH")
        # Preflight ALL days before writing ANY objects. Existing partitions
        # must match the pinned source; no silent score or schedule rewrites.
        for manifest, payload in dry["prepared"]:
            league, day = manifest["league"], date.fromisoformat(manifest["date"])
            rows = read_day(store, league, manifest["season"], day)
            if rows:
                from app.storage.r2 import parquet_rows
                expected = parquet_rows(payload)
                if rows != expected:
                    raise ValueError("EXISTING_DAY_CONFLICT")
                existing.append((league, manifest["date"]))
        for manifest, payload in dry["prepared"]:
            publish_day(store, manifest, payload)
            confirmed = read_day(store, manifest["league"], manifest["season"],
                                 date.fromisoformat(manifest["date"]))
            from app.storage.r2 import parquet_rows
            if confirmed != parquet_rows(payload):
                raise ValueError("R2_POSTWRITE_READBACK_MISMATCH")
    finally:
        close = getattr(getattr(store, "client", None), "close", None)
        if callable(close):
            close()
    return {"status": "R2_UPCOMING_VERIFIED", "start": dry["start"], "end": dry["end"],
            "receipts": dry["receipts"], "already_present": len(existing),
            "blocked": dry["blocked"], "postgresql": "NOT_USED",
            "odds": "NOT_COLLECTED"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=date.fromisoformat)
    parser.add_argument("--days", type=int, default=MAX_DAYS)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--approval", default="")
    args = parser.parse_args()
    start = args.start or datetime.now(ZoneInfo("Europe/Istanbul")).date()
    try:
        dry = plan(start, days=args.days)
        if not args.live:
            print(json.dumps({k: v for k, v in dry.items()
                              if k != "prepared"}, ensure_ascii=False))
            return 0 if dry["status"] != "SOURCE_VERIFICATION_BLOCKED" else 1
        if not args.approval:
            raise ValueError("EXPLICIT_APPROVAL_REQUIRED")
        result = execute(dry, approval=args.approval)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except Exception as exc:
        # Do not print provider errors or connection strings.
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)
                          if str(exc) in {"UNVERIFIED_BATCH", "APPROVAL_MISMATCH",
                                           "R2_BUCKET_MISMATCH", "EXISTING_DAY_CONFLICT",
                                           "R2_POSTWRITE_READBACK_MISMATCH",
                                           "INVALID_WINDOW", "OUTSIDE_UPCOMING_WINDOW",
                                           "SEASON_OUT_OF_SCOPE", "EXPLICIT_APPROVAL_REQUIRED"}
                          else "SOURCE_OR_ARCHIVE_PREFLIGHT_FAILED"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
