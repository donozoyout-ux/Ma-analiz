"""Read-only full archive audit for the existing daily prediction model.

Run with python -m scripts.audit_prediction_calibration from the backend.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
import json

from botocore.config import Config

from app.analysis.archive_readback import read_prediction_history
from app.analysis.daily_prediction import MARKETS, VERSION, calibrate
from app.analysis.r2_match_analysis import ISTANBUL, cutoff_at
from app.api.daily_fixtures import approved_catalog
from app.api.r2_daily_bulletin import _season
from app.core.config import Settings
from app.jobs.daily_analysis_worker import ArchiveReads
from app.jobs.european_league_r2 import BUCKET, LEAGUES, source_block, source_for
from app.storage.r2 import R2ObjectStore


def audit(day, settings):
    season = _season(day)
    cutoff = min(cutoff_at(day), datetime.now(ISTANBUL))
    store = R2ObjectStore(settings=settings, client_config=Config(
        connect_timeout=2, read_timeout=3, retries={"total_max_attempts": 1}, max_pool_connections=32))

    def read_league(league):
        if blocked := source_block(league, season):
            return {"league": league, "status": blocked}
        reads = ArchiveReads(store, limit=900)
        try:
            index = read_prediction_history(reads, league, season, day, full=True, cached=False)
            known = [row for row in index.rows if row["observed_at"] is not None and row["observed_at"] < cutoff]
            stats = calibrate(known)
            stats["markets"] = {market: stats["markets"].get(market, {"passed": False, "n": 0})
                                for market in MARKETS}
            known_by_season = {scope["season"]: sum(row["season"] == scope["season"] for row in known)
                               for scope in index.scopes}
            result = {"league": league, "status": "VERIFIED", "scopes": index.scopes, "known_before_cutoff": known_by_season,
                      "holdout": stats, "r2_operations": dict(reads.calls)}
        except Exception as error:
            result = {"league": league, "status": "HISTORY_UNAVAILABLE", "error_type": type(error).__name__,
                      "r2_operations": dict(reads.calls)}
        pin = source_for(league, season)
        try:
            receipt, fixtures = approved_catalog(pin)
            dates = [row["date"] for row in fixtures]
            result["catalog"] = {"revision": pin.revision, "source": pin.url, "sha256": receipt["raw_sha256"],
                                 "dated": len(dates), "first_date": min(dates), "last_date": max(dates),
                                 "scores": receipt["scores"], "undated": receipt["undated"]}
        except Exception as error:
            result["catalog"] = {"status": "SOURCE_UNAVAILABLE", "error_type": type(error).__name__}
        return result

    try:
        if store.bucket != BUCKET:
            raise ValueError("ARCHIVE_BUCKET_MISMATCH")
        with ThreadPoolExecutor(max_workers=3) as pool:
            leagues = list(pool.map(read_league, LEAGUES))
        return {"as_of": cutoff.isoformat(), "day": day.isoformat(), "model": VERSION, "leagues": leagues}
    finally:
        store.client.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", type=date.fromisoformat, required=True)
    parser.add_argument("--env-file")
    args = parser.parse_args()
    settings = Settings(_env_file=args.env_file) if args.env_file else Settings()
    print(json.dumps(audit(args.day, settings), ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
