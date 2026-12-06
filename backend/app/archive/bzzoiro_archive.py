"""Bzzoiro local archive: Parquet partitions, SHA-256 manifests, R2 read-only comparison.

All operations are local-only. No production R2 writes, no production PostgreSQL writes.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from app.storage.r2 import parquet_bytes, parquet_row_count, parquet_rows, InMemoryObjectStore

BZZOIRO_DATA_DIR = Path(os.environ.get("BZZOIRO_DATA_DIR", "data/bzzoiro"))
ARCHIVE_DIR = BZZOIRO_DATA_DIR / "archive"
MANIFEST_PATH = BZZOIRO_DATA_DIR / "manifest.json"
COMPARISON_PATH = BZZOIRO_DATA_DIR / "comparison_report.json"


def _safe_partition(value: str) -> str:
    if not value or value in {".", ".."}:
        raise ValueError(f"Unsafe archive path segment: {value!r}")
    return value


def write_league_season_parquet(
    league: str, season: str, rows: list[dict],
) -> dict[str, Any]:
    """Write one Parquet partition per league×season with SHA-256 verification.

    All rows for the league×season are written to a single partition keyed by
    season/league (no date sharding) since historical backfill is date-scoped
    and we want one transfer package per league×season.
    """
    if not rows:
        return {"status": "SKIPPED", "rows": 0, "reason": "NO_ROWS"}
    league, season = _safe_partition(league), _safe_partition(season)
    dir_path = ARCHIVE_DIR / f"season={season}" / f"league={league}"
    dir_path.mkdir(parents=True, exist_ok=True)
    path = dir_path / "data.parquet"
    payload = parquet_bytes(rows)
    checksum = hashlib.sha256(payload).hexdigest()
    row_count = parquet_row_count(payload)
    existing_checksum = None
    if path.exists():
        try:
            existing_checksum = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            pass
    if existing_checksum == checksum:
        return {
            "status": "SUCCESS",
            "key": str(path),
            "rows": row_count,
            "size": len(payload),
            "checksum": checksum,
            "reason": "EXISTING_IDENTICAL",
        }
    path.write_bytes(payload)
    return {
        "status": "SUCCESS",
        "key": str(path),
        "rows": row_count,
        "size": len(payload),
        "checksum": checksum,
    }


def generate_manifest(league_seasons: list[tuple[str, str]]) -> dict[str, Any]:
    """Generate a manifest with SHA-256 and row count for each league×season archive."""
    manifest: dict[str, Any] = {
        "provider": "bzzoiro",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "format": "parquet/zstd",
        "entries": [],
    }
    for league, season in league_seasons:
        league, season = _safe_partition(league), _safe_partition(season)
        path = ARCHIVE_DIR / f"season={season}" / f"league={league}" / "data.parquet"
        entry: dict[str, Any] = {"league": league, "season": season}
        if path.exists():
            payload = path.read_bytes()
            entry["key"] = str(path)
            entry["size"] = len(payload)
            entry["sha256"] = hashlib.sha256(payload).hexdigest()
            try:
                entry["row_count"] = parquet_row_count(payload)
            except Exception:
                entry["row_count"] = None
            entry["exists"] = True
        else:
            entry["exists"] = False
            entry["row_count"] = 0
        manifest["entries"].append(entry)
    MANIFEST_PATH.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def verify_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    """Verify SHA-256 and row count for each manifest entry."""
    results: dict[str, Any] = {"verified": 0, "failed": 0, "missing": 0, "details": []}
    for entry in manifest.get("entries", []):
        detail = {"league": entry["league"], "season": entry["season"], "status": "ok"}
        if not entry.get("exists"):
            detail["status"] = "missing"
            results["missing"] += 1
        else:
            path = Path(entry["key"])
            try:
                payload = path.read_bytes()
                actual_sha = hashlib.sha256(payload).hexdigest()
                actual_rows = parquet_row_count(payload)
                if actual_sha != entry.get("sha256"):
                    detail["status"] = "sha256_mismatch"
                    results["failed"] += 1
                elif actual_rows != entry.get("row_count"):
                    detail["status"] = "row_count_mismatch"
                    results["failed"] += 1
                else:
                    detail["status"] = "verified"
                    results["verified"] += 1
                detail["actual_sha256"] = actual_sha
                detail["actual_row_count"] = actual_rows
            except Exception as exc:
                detail["status"] = f"error: {exc}"
                results["failed"] += 1
        results["details"].append(detail)
    return results


def readback_parquet(league: str, season: str) -> list[dict]:
    """Isolated readback: read a Parquet partition and return decoded rows."""
    league, season = _safe_partition(league), _safe_partition(season)
    path = ARCHIVE_DIR / f"season={season}" / f"league={league}" / "data.parquet"
    if not path.exists():
        return []
    return parquet_rows(path.read_bytes())


def compare_against_r2_readonly(
    store: Any, league: str, season: str,
) -> dict[str, Any]:
    """Compare local archive against existing R2 archive (read-only, no writes).

    Uses the existing R2 ObjectStore to read (never write) R2 partitions for the
    same league×season and reports missing scores, date mismatches, and coverage.
    """
    report: dict[str, Any] = {
        "league": league,
        "season": season,
        "local_rows": 0,
        "r2_rows": 0,
        "missing_scores": [],
        "date_mismatches": [],
        "coverage": {},
    }
    local_rows = readback_parquet(league, season)
    report["local_rows"] = len(local_rows)

    # Read R2 partitions read-only for this league×season across all dates
    r2_prefix = f"matches/season={season}/league={league}/"
    try:
        r2_objects = store.list_objects(prefix=r2_prefix)
    except Exception:
        r2_objects = []

    r2_rows: list[dict] = []
    for obj in r2_objects:
        try:
            payload = store.get_object(obj.key)
            rows = parquet_rows(payload)
            r2_rows.extend(rows)
        except Exception:
            continue
    report["r2_rows"] = len(r2_rows)

    # Build lookup by provider_match_id
    r2_by_id: dict[str, dict] = {}
    for row in r2_rows:
        mid = str(row.get("provider_match_id", ""))
        r2_by_id[mid] = row

    local_by_id: dict[str, dict] = {}
    for row in local_rows:
        mid = str(row.get("provider_match_id", ""))
        local_by_id[mid] = row

    # Missing scores: in R2 but score is null/missing, or local has score R2 doesn't
    for mid, r2_row in r2_by_id.items():
        local_row = local_by_id.get(mid)
        r2_home = r2_row.get("home_score")
        r2_away = r2_row.get("away_score")
        if r2_home is None or r2_away is None:
            report["missing_scores"].append({
                "provider_match_id": mid,
                "home": r2_row.get("home_team"),
                "away": r2_row.get("away_team"),
                "r2_home_score": r2_home,
                "r2_away_score": r2_away,
                "local_home_score": local_row.get("home_score") if local_row else None,
                "local_away_score": local_row.get("away_score") if local_row else None,
            })
        # Date mismatch
        local_kickoff = local_row.get("kickoff_utc") if local_row else None
        r2_kickoff = r2_row.get("kickoff_utc")
        if local_kickoff and r2_kickoff and str(local_kickoff) != str(r2_kickoff):
            report["date_mismatches"].append({
                "provider_match_id": mid,
                "local_kickoff": str(local_kickoff),
                "r2_kickoff": str(r2_kickoff),
            })

    # Coverage stats
    local_with_corners = sum(1 for r in local_rows if r.get("home_corners") is not None or r.get("away_corners") is not None)
    local_with_cards = sum(1 for r in local_rows if r.get("home_yellow_cards") is not None or r.get("away_yellow_cards") is not None)
    report["coverage"] = {
        "local_total": len(local_rows),
        "local_with_corners": local_with_corners,
        "local_with_cards": local_with_cards,
        "local_corner_pct": round(local_with_corners / len(local_rows) * 100, 1) if local_rows else 0,
        "local_card_pct": round(local_with_cards / len(local_rows) * 100, 1) if local_rows else 0,
        "r2_total": len(r2_rows),
    }
    return report


def save_comparison_report(report: dict[str, Any]) -> None:
    COMPARISON_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


def load_comparison_report() -> dict[str, Any] | None:
    if COMPARISON_PATH.exists():
        try:
            return json.loads(COMPARISON_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
    return None
