"""Partial archive recovery builder for partitions with date-mismatch quarantine rows.

Never modifies original Parquet files and never fabricates/shifts dates without proof.
Extracts only zero-conflict verified Bzzoiro rows into separate candidate Parquets
with a SHA-256 manifest ready for future controlled transfer.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any

from app.analysis.archive_readback import merge_with_bzzoiro, read_analysis_archive
from app.archive.bzzoiro_reader import (
    BZZOIRO_POLICY_VERSION,
    bzzoiro_manifest_r2_key,
    bzzoiro_r2_key,
    read_local_bzzoiro_archive,
)
from app.jobs.european_league_r2 import source_block
from app.storage.r2 import parquet_bytes, parquet_row_count


def build_recovered_candidates(
    *,
    original_archive_dir: Path,
    recovered_dir: Path,
    store: Any,
    targets: list[tuple[str, str]],
    output_manifest_path: Path | None = None,
) -> dict[str, Any]:
    """Build clean partial Parquet candidates by excluding quarantined rows only."""
    import pyarrow.parquet as pq

    entries: list[dict[str, Any]] = []
    totals = {
        "partitions": 0,
        "recovered_rows": 0,
        "quarantined_rows": 0,
        "recovered_bytes": 0,
        "goals": 0,
        "corners": 0,
        "yellow_cards": 0,
        "red_cards": 0,
    }

    for league, season in targets:
        if source_block(league, season) == "BLOCKED_SOURCE_LICENSE":
            continue

        orig_path = original_archive_dir / f"season={season}" / f"league={league}" / "data.parquet"
        raw_table = pq.ParquetFile(orig_path).read().to_pylist()
        bzz_res = read_local_bzzoiro_archive(original_archive_dir, league, season, respect_license_block=True)
        of_rows = read_analysis_archive(store, league, season)

        _, quarantined = merge_with_bzzoiro(of_rows, bzz_res.rows)
        quarantined_pairs = {
            (q["home_provider_team_id"], q["away_provider_team_id"], q["bzzoiro_date"])
            for q in quarantined
            if q.get("reason") == "DATE_MISMATCH_REVIEW"
        }

        clean_norm_ids = {
            r["provider_match_id"]
            for r in bzz_res.rows
            if (r["home_provider_team_id"], r["away_provider_team_id"], r["date"]) not in quarantined_pairs
        }
        clean_raw_rows = [
            raw for raw in raw_table
            if str(raw.get("provider_match_id") or "").strip() in clean_norm_ids
        ]

        out_dir = recovered_dir / f"season={season}" / f"league={league}"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_parquet = out_dir / "data.parquet"
        payload = parquet_bytes(clean_raw_rows)
        out_parquet.write_bytes(payload)
        sha256 = hashlib.sha256(payload).hexdigest()
        row_count = parquet_row_count(payload)

        clean_norm = [r for r in bzz_res.rows if r["provider_match_id"] in clean_norm_ids]
        goals = sum(1 for r in clean_norm if r["regulation"] is not None)
        corners = sum(1 for r in clean_norm if r["corners"] is not None)
        yellow = sum(1 for r in clean_norm if r["yellow_cards"] is not None)
        red = sum(1 for r in clean_norm if r["red_cards"] is not None)
        latest_date = max((r["date"] for r in clean_norm), default=None)

        totals["partitions"] += 1
        totals["recovered_rows"] += len(clean_raw_rows)
        totals["quarantined_rows"] += len(quarantined)
        totals["recovered_bytes"] += len(payload)
        totals["goals"] += goals
        totals["corners"] += corners
        totals["yellow_cards"] += yellow
        totals["red_cards"] += red

        entries.append({
            "league": league,
            "season": season,
            "recovered_path": str(out_parquet),
            "r2_key": bzzoiro_r2_key(league, season),
            "r2_manifest_key": bzzoiro_manifest_r2_key(league, season),
            "sha256": sha256,
            "size_bytes": len(payload),
            "row_count": row_count,
            "original_rows": len(raw_table),
            "quarantined_rows": len(quarantined),
            "latest_match_date": latest_date,
            "coverage": {
                "goals": goals,
                "corners": corners,
                "yellow_cards": yellow,
                "red_cards": red,
            },
            "policy": BZZOIRO_POLICY_VERSION,
            "status": "RECOVERED_CANDIDATE",
        })

    manifest = {
        "version": "v5.8.1-recovered-candidates",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "policy": BZZOIRO_POLICY_VERSION,
        "super_lig_2026_2027_excluded": True,
        "original_parquets_modified": False,
        "r2_write_performed": False,
        "totals": totals,
        "entries": entries,
    }
    if output_manifest_path is not None:
        output_manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest
