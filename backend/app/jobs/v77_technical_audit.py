"""Offline, read-only technical audit of the pinned V7.2 archive.

Run from backend: python -m app.jobs.v77_technical_audit --root <isolated>
No provider requests, database writes, R2 writes, or training. Output contains
aggregate counts only; availability at historical prediction time is not implied.
"""
import argparse
from collections import Counter
from datetime import datetime
import json
from pathlib import Path

from app.archive.versioned_archive import Archive
from app.api.v751_history_coverage import BASE_PIN

FIELDS = {
    "corners": ("home_corners", "away_corners"),
    "first_half_corners": ("first_half_home_corners", "first_half_away_corners"),
    "yellow_cards": ("home_yellow_cards", "away_yellow_cards"),
    "red_cards": ("home_red_cards", "away_red_cards"),
}
METRICS = (*FIELDS, "referee")


def timestamp(value):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return False
    return isinstance(value, datetime) and value.tzinfo is not None and value.utcoffset() is not None


def available(row):
    evidence = timestamp(row.get("technical_observed_at"))
    result = {key: evidence and all(type(row.get(field)) is int and row[field] >= 0 for field in fields)
              for key, fields in FIELDS.items()}
    referee = row.get("referee")
    result["referee"] = evidence and ((isinstance(referee, str) and bool(referee.strip()))
                                     or (type(referee) is int and referee > 0))
    return result


def audit(archive):
    parts = []
    total = Counter()
    for i, p in enumerate(archive.parts):
        rows = archive.partition(i)
        if len(rows) != p["rows"]:
            raise ValueError("PARTITION_COUNT_MISMATCH")
        counts = Counter()
        for row in rows:
            flags = available(row)
            counts.update(k for k, v in flags.items() if v)
            counts["full"] += int(all(flags.values()))
        n = len(rows)
        missing = {k: n - counts[k] for k in METRICS}
        parts.append({"league": p["league"], "season": p["season"], "matches": n,
                      "available": {k: counts[k] for k in METRICS}, "missing": missing,
                      "full_technical": counts["full"], "incomplete": n-counts["full"]})
        total.update(counts)
        total["matches"] += n
    n = total["matches"]
    return {"manifest": archive.pin, "matches": n,
            "available": {k: total[k] for k in METRICS},
            "missing": {k: n-total[k] for k in METRICS},
            "full_technical": total["full"], "incomplete": n-total["full"],
            "partitions": sorted(parts, key=lambda p:(p["league"], p["season"])),
            "provider_requests": 0, "r2_writes": 0, "database_writes": 0,
            "training": False}


def run(root):
    root = Path(root).resolve(strict=True)
    def read(key):
        path = (root / key).resolve(strict=True)
        if not path.is_relative_to(root) or path.stat().st_size > 16_777_216:
            raise ValueError("ARCHIVE_PATH_OR_SIZE")
        return path.read_bytes()
    archive = Archive(read, BASE_PIN)
    report = audit(archive)
    if report["matches"] != 6339 or len(report["partitions"]) != 23:
        raise ValueError("PINNED_SCOPE_MISMATCH")
    report["status"] = "VERIFIED_LOCAL_AUDIT"
    report["manifest_full_non_null_reference"] = 5291
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, help="Local v721-rc/isolated archive root")
    args = parser.parse_args()
    print(json.dumps(run(args.root), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
