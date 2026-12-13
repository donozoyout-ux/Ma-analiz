"""Offline V7.3.2 archive inventory. Reads pinned packages; no provider calls or writes."""
import argparse
from collections import Counter
from datetime import date
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from app.archive.versioned_archive import Archive, CUPS, digest
from app.jobs.v515_archive import read_receipt

PIN = "fa8bed7ce653704d27a7f459d58debf2ccd61042269575ccb58a39ec9acdfe82"
IST = ZoneInfo("Europe/Istanbul")
FIELDS = ("corners", "first_half_corners", "yellow_cards", "red_cards")


def pair(row, field):
    prefix, suffix = ("first_half_", "_corners") if field == "first_half_corners" else ("", "_" + field)
    values = tuple(row.get(prefix + side + suffix) for side in ("home", "away"))
    return values if all(type(x) is int and x >= 0 for x in values) else None


def key(league, day, home, away):
    if not all(type(x) is int and x > 0 for x in (home, away)) or home == away:
        return None
    date.fromisoformat(day)
    return league, day, home, away


def historical_key(row):
    try:
        ids = [json.loads(row[s + "_identity"]) for s in ("home", "away")]
        if any(not isinstance(i, list) or len(i) != 2 or i[0] != "bzzoiro" for i in ids):
            return None
        return key(row["league"], row["date"], ids[0][1], ids[1][1])
    except (ValueError, TypeError, KeyError, IndexError):
        return None


def audit(package, history_manifest, history_root):
    package, history_manifest, history_root = map(Path, (package, history_manifest, history_root))
    def read(k):
        p = (package / k).resolve()
        if not p.is_relative_to(package.resolve()) or not p.is_file() or p.stat().st_size > 16_777_216:
            raise ValueError("PACKAGE_PATH_OR_SIZE")
        return p.read_bytes()
    archive = Archive(read, PIN)
    current = {}
    cups = {lg: Counter() for lg in CUPS}
    for i, part in enumerate(archive.parts):
        for row in archive.partition(i):
            k = key(row["league"], row["kickoff_utc"].astimezone(IST).date().isoformat(),
                    row["home_provider_team_id"], row["away_provider_team_id"])
            score = pair(row, "score")
            if k is None or score is None or k in current:
                raise ValueError("CURRENT_IDENTITY_OR_SCORE_CONFLICT")
            current[k] = score
            if row["league"] in cups:
                counts = cups[row["league"]]
                counts["matches"] += 1
                for field in FIELDS:
                    present = pair(row, field) is not None
                    counts[field + "_missing"] += int(not present)
                    counts[field + "_without_observation"] += int(present and not row.get("technical_observed_at"))
    if len(current) != 6339:
        raise ValueError("CURRENT_COUNT")
    raw = history_manifest.read_bytes()
    if history_manifest.name != digest(raw) + ".json" or len(raw) > 16_777_216:
        raise ValueError("HISTORY_MANIFEST_HASH")
    historical = json.loads(raw)
    if historical.get("status") != "ISOLATED_EVIDENCE_RECOVERY_COMPLETE":
        raise ValueError("HISTORY_MANIFEST_STATUS")
    seen = set()
    counts = Counter()
    for part in historical["partitions"]:
        for row in read_receipt(part["parquet"], history_root):
            counts["rows"] += 1
            if (row["league"], row["season"]) != (part["league"], part["season"]):
                raise ValueError("HISTORY_SCOPE")
            k = historical_key(row)
            score = pair(row, "score")
            if k is None or score is None:
                counts["identity_or_score_review"] += 1
                continue
            if k in seen:
                counts["duplicate_identity_review"] += 1
                continue
            seen.add(k)
            if k in current:
                counts["exact_score_overlap" if current[k] == score else "score_conflict"] += 1
            else:
                counts["unmatched_identity_candidate"] += 1
    if counts["rows"] != historical["rows"]:
        raise ValueError("HISTORY_ROW_COUNT")
    return {"status": "LOCAL_AUDIT_ONLY", "current_verified_package": len(current),
            "historical": dict(counts), "uefa_technical": {k: dict(v) for k,v in cups.items()},
            "net_new_certified": 0, "target": 50000, "remaining_certified": 50000-len(current),
            "production_writes": 0, "provider_requests": 0, "promotion": "NO_GO"}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--package", required=True)
    p.add_argument("--history-manifest", required=True)
    p.add_argument("--history-root", required=True)
    a = p.parse_args()
    print(json.dumps(audit(a.package, a.history_manifest, a.history_root), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
