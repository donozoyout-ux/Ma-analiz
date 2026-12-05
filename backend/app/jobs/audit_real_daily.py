"""Read-only real-source fixture and calibration audit for an operator."""
from argparse import ArgumentParser
from datetime import date, datetime
import json
from pathlib import Path
from time import monotonic

from botocore.config import Config
from dotenv import dotenv_values

from app.analysis.daily_preview import prepare_previews
from app.api.daily_fixtures import ISTANBUL, collect_fixtures
from app.core.config import Settings
from app.jobs.daily_analysis_worker import ArchiveReads
from app.jobs.european_league_r2 import BUCKET, SEASONS
from app.api.r2_daily_bulletin import _season
from app.storage.r2 import R2ObjectStore


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--day", type=date.fromisoformat, required=True)
    parser.add_argument("--compare-day", type=date.fromisoformat, action="append", default=[])
    parser.add_argument("--r2-env-file", type=Path)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--history-seconds", type=float, default=7)
    args = parser.parse_args()
    now = datetime.now(ISTANBUL)
    days = sorted({args.day, *args.compare_day})
    if (len(days) > 7 or not 1 <= args.history_seconds <= 120
            or any(_season(day) not in SEASONS or not -3 <= (day - now.date()).days <= 7 for day in days)):
        parser.error("Use at most seven dates in the supported source window and a bounded history budget.")
    names = {"R2_ENDPOINT", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET", "R2_REGION"}
    values = dotenv_values(args.r2_env_file) if args.r2_env_file else {}
    settings = Settings(_env_file=None, **{k.lower(): v for k, v in values.items() if k in names})
    if not settings.r2_configured or settings.r2_bucket != BUCKET:
        parser.error("A configured, approved R2 read adapter is required.")
    store = R2ObjectStore(settings=settings, client_config=Config(connect_timeout=2, read_timeout=3,
                                                                  retries={"total_max_attempts": 1}))
    try:
        start = monotonic()
        fixtures = [collect_fixtures(ArchiveReads(store, 180), day, now) for day in days]
        actual_day = next(item for item in fixtures if item["day"] == args.day.isoformat())
        previews = prepare_previews(store, actual_day, datetime.now(ISTANBUL),
                                    deadline=monotonic() + args.history_seconds, cached=False)
        report = {"mode": "PRODUCTION_READ_ONLY", "observed_at": now.isoformat(), "fixtures": fixtures,
                  "previews": previews, "elapsed_seconds": round(monotonic() - start, 2)}
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"fixtures": [{"day": item["day"], "source_matches": len(item["matches"]),
                                        "r2_partition": item["partition_matches"],
                                        "linked_r2": item["linked_archive_matches"],
                                        "timed": item["timed_matches"], "failures": item["failures"]}
                                       for item in fixtures],
                          "preview": previews["metrics"], "calibration": previews["calibrations"],
                          "skipped": previews["skipped"], "elapsed_seconds": report["elapsed_seconds"]}))
    finally:
        store.client.close()


if __name__ == "__main__":
    main()
