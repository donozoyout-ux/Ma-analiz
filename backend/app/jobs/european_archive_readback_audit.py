"""Independent R2 read-only inventory and consumer sample export."""
from datetime import datetime
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from app.analysis.archive_readback import read_analysis_archive
from app.jobs.archive_inventory import match_key
from app.jobs.european_league_r2 import (
    BUCKET, LEAGUES, SEASONS, DownloadBudget, digest, download, read_source, source_block, source_for,
)
from app.storage.r2 import R2ObjectStore


def audit(store):
    if store.bucket != BUCKET:
        raise ValueError("R2_BUCKET_MISMATCH")
    now = datetime.now(ZoneInfo("Europe/Istanbul"))
    cutoff = now.replace(hour=0, minute=0, second=0, microsecond=0)
    reports, samples = [], {}
    budget = DownloadBudget(remaining_attempts=len(LEAGUES) * len(SEASONS))
    with httpx.Client(trust_env=False) as client:
        for league in LEAGUES:
            for season in SEASONS:
                if blocked := source_block(league, season):
                    reports.append({"league": league, "season": season, "status": blocked})
                    continue
                source = source_for(league, season)
                raw = download(source, client, budget)
                report, expected = read_source(source, raw)
                archive = read_analysis_archive(store, league, season, expected_raw_sha=digest(raw))
                keys = {match_key(row): row for row in expected}
                seen = set()
                for row in archive:
                    key = match_key(row)
                    score = row["regulation"]
                    if key in seen or key not in keys or score != keys[key]["regulation"]:
                        raise ValueError(f"SOURCE_SCORE_OR_IDENTITY_CONFLICT {league} {season} {key}")
                    if score is not None and row["date"] > now.date().isoformat():
                        raise ValueError(f"FUTURE_SOURCE_SCORE {league} {season} {key}")
                    seen.add(key)
                missing = [row for key, row in keys.items() if key not in seen]
                verified_scores = sum(row["regulation"] is not None for row in archive)
                eligible = sum(row["regulation"] is not None and row["observed_at"] is not None
                               and row["observed_at"] < now and row["date"] < str(now.date())
                               for row in archive)
                before_today = sum(row["regulation"] is not None and row["observed_at"] is not None
                                   and row["observed_at"] < cutoff and row["date"] < str(now.date())
                                   for row in archive)
                pub = {**report, "status": "VERIFIED", "verified": len(archive),
                       "verified_scores": verified_scores, "verified_fixtures_only": len(archive)-verified_scores,
                       "missing_scored": sum(row["regulation"] is not None for row in missing),
                       "missing_unscored": sum(row["regulation"] is None for row in missing),
                       "missing_dates": sorted({row["date"] for row in missing}),
                       "analysis_eligible_as_of_now": eligible,
                       "analysis_eligible_at_day_start": before_today}
                reports.append(pub)
                if season == "2024-2025":
                    samples[league] = archive
                print("R2_SCOPE", json.dumps(pub, ensure_ascii=False), flush=True)
    return {"observed_at": now.isoformat(), "reports": reports}, samples


if __name__ == "__main__":
    store = R2ObjectStore()
    try:
        inventory, samples = audit(store)
    finally:
        store.client.close()
    Path("independent-r2-inventory.json").write_text(json.dumps(inventory, indent=2), encoding="utf-8")
    Path("analysis-consumer-samples.json").write_text(json.dumps(samples, default=str), encoding="utf-8")
