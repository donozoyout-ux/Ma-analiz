"""Count observed fields on a bounded recent finished-match sample per priority league."""
import argparse
from datetime import datetime, timedelta
import json
import os

import httpx

from app.providers.v6_daily import BZZ, ISTANBUL, LEAGUES, SourceFailure, Sources, bzz_observation, local_day
from app.providers.result_sources import score

FIELDS = ("goals", "corners", "first_half_corners", "yellow_cards", "red_cards", "referee")


def count_pair(info, field):
    prefix = "first_half_" if field == "first_half_corners" else ""
    key = "corners" if prefix else field
    return score(*(info.get(f"{prefix}{side}_{key}") for side in ("home", "away"))) is not None


def audit(client, token, first, last, sample):
    source = Sources(client, token=token, bzz_allowed=True, limit=13 * (1 + 2 * sample))
    by_league = {}
    for league_id, league in LEAGUES.items():
        totals = dict.fromkeys(FIELDS, 0)
        record = by_league[league] = {"sample": 0, "returned": 0, "stats_ok": 0, "observed": totals, "errors": []}
        try:
            page = source.get("bzzoiro", f"{BZZ}/events/", {
                "league_id": league_id, "status": "finished", "date_from": first.isoformat(),
                "date_to": last.isoformat(), "limit": min(200, sample * 4),
            })
            record["returned"] = page["count"]
            rows = [bzz_observation(raw, league) for raw in page["results"] if raw["league_id"] == league_id]
        except (SourceFailure, KeyError, TypeError, ValueError) as exc:
            record["errors"].append(str(exc) if isinstance(exc, SourceFailure) else "SCHEMA_ERROR")
            continue
        ordered = sorted((row for row in rows if row["status"] == "REPORTED_FINAL"
                          and first <= local_day(row) <= last), key=lambda row: row["kickoff"], reverse=True)
        seen = set()
        for row in ordered:
            if row["source_id"] in seen:
                continue
            seen.add(row["source_id"])
            record["sample"] += 1
            totals["goals"] += row["score"] is not None
            try:
                info = source.technical(row)
                record["stats_ok"] += 1
                for field in FIELDS[1:-1]:
                    totals[field] += count_pair(info, field)
                totals["referee"] += info["referee"] is not None
            except (SourceFailure, KeyError, TypeError, ValueError, AttributeError) as exc:
                record["errors"].append(str(exc) if isinstance(exc, SourceFailure) else "SCHEMA_ERROR")
            if record["sample"] >= sample:
                break
        record["errors"] = sorted(set(record["errors"]))
    return {"first": first.isoformat(), "last": last.isoformat(), "per_league_limit": sample,
            "per_league": by_league, "quota": source.quota(), "optional_errors": dict(source.technical_errors)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matches-per-league", type=int, choices=range(1, 11), default=6)
    args = parser.parse_args()
    last = datetime.now(ISTANBUL).date() - timedelta(days=1)
    with httpx.Client(timeout=httpx.Timeout(12, connect=4), headers={"User-Agent": "MacAnaliz-V6-audit/1.0"},
                      follow_redirects=False) as client:
        result = audit(client, os.environ["BZZOIRO_API_KEY"], last - timedelta(days=27), last, args.matches_per_league)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
