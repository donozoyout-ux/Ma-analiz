"""Explicit offline archive + verified bulletin rehearsal; no live source calls."""
from argparse import ArgumentParser
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import json

from app.analysis.v66_archive_forecast import build_forecast
from app.jobs.v66_daily_worker import V66DailyWorker, IST
from app.storage.r2_daily import MAX_BYTES, canonical, instant, prepare
from app.storage.r2_persistent_store import PersistentObjectStore
from app.storage.r2_prediction_ledger import require_hash
from local_archive import archive, PIN


def load_bulletin(path, expected_sha):
    require_hash(expected_sha)
    with Path(path).open("rb") as handle:
        raw = handle.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES or sha256(raw).hexdigest() != expected_sha:
        raise ValueError("BULLETIN_FILE_INTEGRITY")
    bulletin = json.loads(raw)
    day = date.fromisoformat(bulletin["day"])
    observed = instant(bulletin["observed_at"])
    if canonical(prepare(day, bulletin, observed)) != raw:
        raise ValueError("BULLETIN_FILE_SCHEMA")
    return bulletin


def rehearse(root, store_root, bulletin_path, bulletin_sha):
    bulletin = load_bulletin(bulletin_path, bulletin_sha)
    now = datetime.now(timezone.utc)
    observed = instant(bulletin["observed_at"])
    day = date.fromisoformat(bulletin["day"])
    if not observed <= now or now-observed > timedelta(minutes=15):
        raise ValueError("FRESH_BULLETIN_REQUIRED")
    if not 0 <= (day-now.astimezone(IST).date()).days <= 1:
        raise ValueError("BULLETIN_DAY_OUTSIDE_WINDOW")
    if bulletin["failures"]:
        raise ValueError("BULLETIN_PARTIAL")
    if Path(root).resolve() == Path(store_root).resolve():
        raise ValueError("ISOLATED_STORE_MUST_BE_SEPARATE")
    matches, _ = archive(Path(root))
    # Time is measured after loading the verified archive; never backdate capture.
    now = datetime.now(timezone.utc)
    if now-observed > timedelta(minutes=15):
        raise ValueError("FRESH_BULLETIN_REQUIRED")
    worker = V66DailyWorker(
        PersistentObjectStore(root=store_root),
        fixture_loader=lambda *_: bulletin,
        forecast_loader=lambda fixture, stamp: build_forecast(fixture, matches.values(), PIN, bulletin, now=stamp),
    )
    result = worker.run_day(day, now=now)
    return {**result, "archive_manifest": PIN, "bulletin_sha256": bulletin_sha,
            "publishable": False, "promotion": "NO_GO", "outcome_adapter": "NOT_CONNECTED"}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--store-root", type=Path, required=True)
    parser.add_argument("--bulletin", type=Path, required=True)
    parser.add_argument("--bulletin-sha256", required=True)
    parser.add_argument("--isolated", action="store_true", required=True)
    args = parser.parse_args()
    try:
        report = rehearse(args.archive_root, args.store_root, args.bulletin, args.bulletin_sha256)
        print(json.dumps(report, ensure_ascii=True))
        return int(report["status"] == "FAILED")
    except Exception as exc:
        print(json.dumps({"status": "BLOCKED", "error_type": type(exc).__name__,
                          "publishable": False, "production_r2_write": 0}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
