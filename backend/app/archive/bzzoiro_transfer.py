"""Read-only transfer readiness & manifest builder for the 21 Bzzoiro Parquet partitions.

Does NOT write to R2 or PostgreSQL, does NOT delete/overwrite existing objects,
and preserves the Super Lig 2026-2027 license policy guard.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any

from app.archive.bzzoiro_reader import (
    ALLOWED_LICENCES,
    BZZOIRO_POLICY_VERSION,
    bzzoiro_manifest_r2_key,
    bzzoiro_r2_key,
    read_local_bzzoiro_archive,
)
from app.jobs.european_league_r2 import LEAGUES, source_block

SEASONS = ("2024-2025", "2025-2026", "2026-2027")


def build_transfer_package(
    local_archive_dir: Path,
    *,
    store: Any | None = None,
    output_path: Path | None = None,
) -> dict[str, Any]:
    """Inspect all 21 local Parquet partitions and build a verified transfer manifest."""
    entries: list[dict[str, Any]] = []
    totals = {
        "partitions": 0,
        "eligible_partitions": 0,
        "rows": 0,
        "goals": 0,
        "corners": 0,
        "yellow_cards": 0,
        "red_cards": 0,
        "quarantined": 0,
        "r2_collisions": 0,
    }

    for season in SEASONS:
        for league in sorted(LEAGUES):
            parquet_path = local_archive_dir / f"season={season}" / f"league={league}" / "data.parquet"
            if not parquet_path.exists():
                entries.append({
                    "league": league,
                    "season": season,
                    "status": "MISSING_LOCAL",
                    "transfer_eligible": False,
                })
                continue

            totals["partitions"] += 1
            payload = parquet_path.read_bytes()
            sha256 = hashlib.sha256(payload).hexdigest()
            res = read_local_bzzoiro_archive(local_archive_dir, league, season)
            r2_key = bzzoiro_r2_key(league, season)
            manifest_key = bzzoiro_manifest_r2_key(league, season)

            collision = False
            if store is not None:
                collision = (store.head_object(r2_key) is not None) or (store.head_object(manifest_key) is not None)
                if collision:
                    totals["r2_collisions"] += 1

            goals = sum(1 for r in res.rows if r["regulation"] is not None)
            corners = sum(1 for r in res.rows if r["corners"] is not None)
            yellow = sum(1 for r in res.rows if r["yellow_cards"] is not None)
            red = sum(1 for r in res.rows if r["red_cards"] is not None)

            verified_rows = [
                r for r in res.rows
                if r.get("source_licence") in ALLOWED_LICENCES
                and str(r.get("source_url") or "").startswith("https://")
                and r.get("provider_match_id")
                and isinstance(r.get("home_provider_team_id"), int)
                and isinstance(r.get("away_provider_team_id"), int)
                and r.get("home_provider_team_id") != r.get("away_provider_team_id")
            ]
            unverified_excluded = len(res.rows) - len(verified_rows)

            totals["rows"] += len(res.rows)
            totals["goals"] += goals
            totals["corners"] += corners
            totals["yellow_cards"] += yellow
            totals["red_cards"] += red
            totals["quarantined"] += len(res.quarantined) + unverified_excluded

            block_reason = source_block(league, season)
            license_hold = block_reason == "BLOCKED_SOURCE_LICENSE"
            eligible = (
                bool(verified_rows)
                and unverified_excluded == 0
                and len(res.quarantined) == 0
                and len(verified_rows) == res.row_count
                and not collision
                and not license_hold
            )
            if eligible:
                totals["eligible_partitions"] += 1
                totals.setdefault("eligible_rows", 0)
                totals["eligible_rows"] += len(verified_rows)

            entries.append({
                "league": league,
                "season": season,
                "local_path": str(parquet_path),
                "r2_key": r2_key,
                "r2_manifest_key": manifest_key,
                "sha256": sha256,
                "size_bytes": len(payload),
                "row_count": res.row_count,
                "valid_rows": len(verified_rows),
                "unverified_excluded": unverified_excluded,
                "quarantined_rows": len(res.quarantined),
                "coverage": {
                    "goals": goals,
                    "corners": corners,
                    "yellow_cards": yellow,
                    "red_cards": red,
                },
                "policy": BZZOIRO_POLICY_VERSION,
                "openfootball_source_block": block_reason,
                "license_policy_hold": license_hold,
                "r2_collision": collision,
                "transfer_eligible": eligible,
                "status": "HOLD_LICENSE_POLICY" if license_hold else "READY_FOR_TRANSFER" if eligible else "HOLD",
            })

    package = {
        "version": "v5.7.3-transfer-package",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "policy": BZZOIRO_POLICY_VERSION,
        "super_lig_license_block_preserved": source_block("tr.1", "2026-2027") == "BLOCKED_SOURCE_LICENSE",
        "r2_write_performed": False,
        "totals": totals,
        "entries": entries,
    }
    if output_path is not None:
        output_path.write_text(json.dumps(package, ensure_ascii=False, indent=2), encoding="utf-8")
    return package
