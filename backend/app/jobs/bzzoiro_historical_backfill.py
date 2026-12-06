"""Controlled, resumable Bzzoiro historical backfill to local storage only.

No production PostgreSQL writes, no production R2 writes, no deploy.
Checkpoints are stored locally as JSON files for resume support.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.providers.base import (
    ProviderAuthError,
    ProviderFailure,
    ProviderNotConfigured,
    ProviderRateLimited,
    ProviderUnavailable,
)
from app.providers.registry import ProviderCaller, create_provider
from app.storage.r2 import parquet_bytes

DATA_DIR = Path(os.environ.get("BZZOIRO_DATA_DIR", "data/bzzoiro"))
CHECKPOINT_DIR = DATA_DIR / "checkpoints"
ARCHIVE_DIR = DATA_DIR / "archive"
RAW_DIR = DATA_DIR / "raw"

_SEASON_RE = re.compile(r"^\d{4}-\d{4}$")


def empty_totals() -> dict[str, int]:
    return dict.fromkeys(
        (
            "records_seen", "matches_seen", "dates_requested", "dates_completed",
            "dates_skipped", "failed_dates", "matches_written", "duplicates",
            "invalid_rows", "r2_objects", "r2_bytes", "checksum_failures",
            "api_calls", "quota_remaining",
        ),
        0,
    )


def _csv_arg(value: str | None) -> list[str] | None:
    if value is None:
        return None
    values = [part.strip() for part in value.split(",") if part.strip()]
    return values or None


def _season_window(season: str) -> tuple[date, date] | None:
    if not _SEASON_RE.match(season or ""):
        return None
    try:
        start_year, end_year = (int(v) for v in season.split("-", maxsplit=1))
    except ValueError:
        return None
    if end_year != start_year + 1:
        return None
    today = datetime.now(timezone.utc).date()
    return date(start_year, 7, 1), min(date(end_year, 6, 30), today)


def _checkpoint_path(league: str, season: str, day: date) -> Path:
    safe = hashlib.sha256(f"{league}:{season}:{day.isoformat()}".encode()).hexdigest()[:32]
    return CHECKPOINT_DIR / f"{league}_{season}_{day.isoformat()}_{safe}.json"


def _load_checkpoint(league: str, season: str, day: date) -> dict[str, Any] | None:
    path = _checkpoint_path(league, season, day)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _save_checkpoint(league: str, season: str, day: date, values: dict[str, Any]) -> None:
    CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
    path = _checkpoint_path(league, season, day)
    record = {"league": league, "season": season, "date": day.isoformat(),
              "updated_at": datetime.now(timezone.utc).isoformat(), **values}
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")


def _archive_path(league: str, season: str, day: date) -> Path:
    return ARCHIVE_DIR / f"season={season}" / f"league={league}" / f"date={day.isoformat()}.parquet"


def _write_local_parquet(league: str, season: str, day: date, rows: list[dict]) -> dict[str, Any]:
    if not rows:
        return {"status": "SKIPPED", "records_written": 0, "reason": "NO_ROWS"}
    path = _archive_path(league, season, day)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = parquet_bytes(rows)
    checksum = hashlib.sha256(payload).hexdigest()
    if path.exists():
        try:
            existing = path.read_bytes()
            if hashlib.sha256(existing).hexdigest() == checksum:
                return {"status": "SUCCESS", "records_written": len(rows),
                        "size_bytes": len(existing), "checksum": checksum, "reason": "EXISTING_IDENTICAL"}
        except OSError:
            pass
    path.write_bytes(payload)
    return {"status": "SUCCESS", "records_written": len(rows),
            "size_bytes": len(payload), "checksum": checksum}


def _read_local_parquet(league: str, season: str, day: date) -> list[dict]:
    path = _archive_path(league, season, day)
    if not path.exists():
        return []
    from app.storage.r2 import parquet_rows
    return parquet_rows(path.read_bytes())


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--league", help="Bzzoiro league IDs, comma-separated")
    parser.add_argument("--season", help="YYYY-YYYY seasons, comma-separated")
    parser.add_argument("--start-date", type=date.fromisoformat)
    parser.add_argument("--end-date", type=date.fromisoformat)
    parser.add_argument("--max-requests", type=int, default=0,
                        help="maximum API requests for this run (0 = unlimited within quota)")
    parser.add_argument("--resume", action="store_true",
                        help="resume from existing local checkpoints")
    parser.add_argument("--dry-run", action="store_true",
                        help="show planned scopes without API calls or writes")
    parser.add_argument("--collect-local", action="store_true",
                        help="store collected provider data locally only (no production writes)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    if not args.collect_local and not args.dry_run:
        print(json.dumps({"status": "BLOCKED", "error_code": "COLLECT_LOCAL_REQUIRED",
                          "hint": "use --collect-local for local-only data collection"}), flush=True)
        return 1
    if args.dry_run and args.collect_local:
        print(json.dumps({"status": "BLOCKED", "error_code": "DRY_RUN_AND_COLLECT_LOCAL_MUTUALLY_EXCLUSIVE"}), flush=True)
        return 1
    if bool(args.start_date) != bool(args.end_date) or (args.start_date and args.end_date < args.start_date):
        print(json.dumps({"status": "FAILED", "error_code": "INVALID_DATE_RANGE"}), flush=True)
        return 2
    leagues = _csv_arg(args.league) or []
    seasons = _csv_arg(args.season) or []
    if not leagues or not seasons:
        print(json.dumps({"status": "BLOCKED", "error_code": "SCOPE_NOT_CONFIGURED",
                          "required": ["--league", "--season"]}), flush=True)
        return 1
    plan: list[dict[str, Any]] = []
    for season in seasons:
        window = _season_window(season)
        if window is None:
            plan.append({"season": season, "status": "SKIPPED", "reason": "INVALID_SEASON_ID"})
            continue
        start_day, end_day = window
        if args.start_date:
            start_day = max(start_day, args.start_date)
        if args.end_date:
            end_day = min(end_day, args.end_date)
        if start_day > end_day:
            plan.append({"season": season, "status": "SKIPPED", "reason": "OUTSIDE_DATE_SCOPE"})
            continue
        for league in leagues:
            plan.append({"league": league, "season": season, "start_date": start_day.isoformat(),
                         "end_date": end_day.isoformat(),
                         "dates_requested": (end_day - start_day).days + 1})
    if args.dry_run:
        print(json.dumps({"status": "DRY_RUN", "scopes": plan, "writes": False,
                          "api_calls": 0, "collect_local": False}, default=str), flush=True)
        return 0

    try:
        provider = create_provider(settings)
    except ProviderNotConfigured as exc:
        print(json.dumps({"status": "BLOCKED", "error_code": exc.code}), flush=True)
        return 1
    except Exception:
        print(json.dumps({"status": "BLOCKED", "error_code": "PROVIDER_INIT_FAILED"}), flush=True)
        return 1

    caller = ProviderCaller(provider, requests_per_minute=min(10, settings.provider_requests_per_minute),
                            max_retries=settings.provider_retry_count)

    totals = empty_totals()
    outcomes: list[dict[str, Any]] = []
    try:
        for scope in plan:
            if scope.get("status") == "SKIPPED":
                outcomes.append(scope)
                continue
            league, season = scope["league"], scope["season"]
            start_day = date.fromisoformat(scope["start_date"])
            end_day = date.fromisoformat(scope["end_date"])
            cursor = start_day
            while cursor <= end_day:
                if args.max_requests and totals["api_calls"] >= args.max_requests:
                    outcomes.append({"league": league, "season": season, "start_date": cursor.isoformat(),
                                     "end_date": end_day.isoformat(), "status": "PARTIAL",
                                     "reason": "MAX_REQUESTS_REACHED", **totals})
                    print(json.dumps({"status": "PARTIAL", "error_code": "MAX_REQUESTS_REACHED",
                                      "completed_scopes": outcomes, **totals}, default=str), flush=True)
                    return 1
                quota = provider.quota_status()
                totals["quota_remaining"] = quota["remaining"]
                if quota["remaining"] <= 0:
                    outcomes.append({"league": league, "season": season, "start_date": cursor.isoformat(),
                                     "end_date": end_day.isoformat(), "status": "PARTIAL",
                                     "reason": "DAILY_QUOTA_EXHAUSTED", **totals})
                    print(json.dumps({"status": "PARTIAL", "error_code": "DAILY_QUOTA_EXHAUSTED",
                                      "completed_scopes": outcomes, **totals}, default=str), flush=True)
                    return 1
                if args.resume:
                    cp = _load_checkpoint(league, season, cursor)
                    if cp and cp.get("status") in {"COMPLETED", "EMPTY"}:
                        totals["dates_skipped"] += 1
                        totals["dates_completed"] += 1
                        cursor += timedelta(days=1)
                        continue
                try:
                    result = _ingest_day(caller, provider, league, season, cursor, totals)
                    item = {"league": league, "season": season, "date": cursor.isoformat(),
                            "status": result["status"], **result}
                    outcomes.append(item)
                    _save_checkpoint(league, season, cursor, {
                        "status": result["status"],
                        "records_seen": result.get("records_seen", 0),
                        "records_written": result.get("records_written", 0),
                        "records_failed": result.get("records_failed", 0),
                        "failed_match_ids": result.get("failed_match_ids", []),
                        "api_calls": totals["api_calls"],
                    })
                    for key in ("records_seen", "matches_seen", "matches_written", "duplicates",
                                "invalid_rows", "r2_objects", "r2_bytes", "api_calls"):
                        totals[key] += int(result.get(key, 0) or 0)
                    totals["dates_requested"] += 1
                    if result["status"] in {"COMPLETED", "EMPTY"}:
                        totals["dates_completed"] += 1
                    elif result["status"] == "PARTIAL":
                        totals["failed_dates"] += 1
                    elif result["status"] == "FAILED":
                        totals["failed_dates"] += 1
                    elif result["status"] == "SKIPPED":
                        totals["dates_skipped"] += 1
                except ProviderRateLimited as exc:
                    totals["failed_dates"] += 1
                    print(json.dumps({"status": "PARTIAL", "error_code": "DAILY_QUOTA_EXHAUSTED",
                                      "retry_after": exc.retry_after, "completed_scopes": outcomes,
                                      **totals}, default=str), flush=True)
                    return 1
                except ProviderAuthError:
                    totals["failed_dates"] += 1
                    print(json.dumps({"status": "FAILED", "error_code": "PROVIDER_AUTH_ERROR",
                                      "completed_scopes": outcomes, **totals}, default=str), flush=True)
                    return 1
                except KeyboardInterrupt:
                    print(json.dumps({"status": "PARTIAL", "error_code": "JOB_INTERRUPTED",
                                      "completed_scopes": outcomes, "resume": "rerun --resume",
                                      **totals}, default=str), flush=True)
                    return 130
                cursor += timedelta(days=1)
    finally:
        close = getattr(provider, "close", None)
        if callable(close):
            close()

    failed = any(item.get("status") in {"FAILED", "PARTIAL"} for item in outcomes)
    total_written = totals["matches_written"]
    status = "FAILED" if failed else "SUCCESS" if total_written or totals["dates_completed"] else "NO_DATA"
    print(json.dumps({"status": status, "scopes": outcomes, **totals}, default=str), flush=True)
    return 1 if failed or status == "NO_DATA" else 0


def _ingest_day(
    caller: ProviderCaller, provider: Any, league: str, season: str, day: date,
    totals: dict[str, int],
) -> dict[str, Any]:
    """Ingest one league/season/day: events + statistics + incidents, stored locally."""
    failed_ids: list[str] = []
    records_seen = 0
    matches_written = 0
    duplicates = 0
    invalid_rows = 0
    seen_by_id: dict[str, dict] = {}

    try:
        events_payload = caller.call("list_events_all", league_id=league, season_id=season,
                                     status="finished", date_from=day, date_to=day)
    except ProviderFailure:
        events_payload = []
    if not isinstance(events_payload, list):
        events_payload = []
    totals["api_calls"] += 1
    records_seen = len(events_payload)

    for event in events_payload:
        if not isinstance(event, dict):
            invalid_rows += 1
            continue
        try:
            match = provider.normalize_event(event)
        except ProviderFailure:
            invalid_rows += 1
            failed_ids.append(str(event.get("id", "unknown")))
            continue
        mid = match["provider_match_id"]
        if mid in seen_by_id:
            if seen_by_id[mid] == match:
                duplicates += 1
            else:
                invalid_rows += 1
                failed_ids.append(f"{mid}:conflicting-duplicate")
            continue
        seen_by_id[mid] = match

    # Enrich each finished match with statistics and incidents
    normalized: list[dict] = []
    for mid, match in seen_by_id.items():
        if match["status"] != "FINISHED":
            continue
        try:
            stats_payload = caller.call("get_event_statistics", mid)
            totals["api_calls"] += 1
            match = provider.enrich_from_statistics(match, stats_payload if isinstance(stats_payload, dict) else {})
        except ProviderFailure:
            pass
        try:
            incidents_payload = caller.call("get_event_incidents", mid)
            totals["api_calls"] += 1
            match = provider.enrich_from_incidents(match, incidents_payload if isinstance(incidents_payload, dict) else {})
        except ProviderFailure:
            pass
        normalized.append(match)

    if normalized:
        receipt = _write_local_parquet(league, season, day, normalized)
        matches_written = receipt["records_written"]

    return {
        "status": "COMPLETED" if normalized else "EMPTY",
        "records_seen": records_seen,
        "matches_seen": records_seen,
        "matches_written": matches_written,
        "duplicates": duplicates,
        "invalid_rows": invalid_rows,
        "r2_objects": 1 if normalized else 0,
        "r2_bytes": 0,
        "failed_match_ids": sorted(set(failed_ids)),
        "records_failed": len(failed_ids),
    }


if __name__ == "__main__":
    sys.exit(main())
