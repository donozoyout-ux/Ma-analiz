"""V7.8 candidate fixture-only scope. Not an archive or publication allowlist.

Converts an isolated audit JSON into a display-only candidate. No provider
requests, database/R2 access, prediction, or scheduler registration.
"""
import argparse
from datetime import date, datetime, timedelta
import json
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfo

IST = ZoneInfo("Europe/Istanbul")
SCOPE = {
    "en.2": ("12", "1111", "Championship"),
    "en.3": ("86", "1655", "League One"),
    "en.4": ("87", "1674", "League Two"),
    "de.2": ("94", "1967", "2. Bundesliga"),
    "nl.1": ("10", "1268", "Eredivisie"),
    "pt.1": ("2", "1310", "Primeira Liga"),
    "sco.1": ("13", "1355", "Scottish Premiership"),
    "gr.1": ("24", "1569", "Yunanistan Süper Ligi"),
}
STATUSES = {
    "NOTSTARTED": "NOT_STARTED", "NOT_STARTED": "NOT_STARTED",
    "SCHEDULED": "NOT_STARTED", "1ST_HALF": "1ST_HALF",
    "2ND_HALF": "2ND_HALF", "HALFTIME": "HALFTIME",
    "LIVE": "LIVE", "IN_PROGRESS": "IN_PROGRESS",
    "FINISHED": "FINISHED", "POSTPONED": "POSTPONED",
    "CANCELLED": "CANCELLED", "CANCELED": "CANCELLED",
    "REPLACED": "REPLACED",
}


def require(ok):
    if not ok:
        raise ValueError("FIXTURE_CANDIDATE_INTEGRITY")


def build(audit):
    day = date.fromisoformat(audit["day"])
    require(audit["r2_writes"] == audit["database_writes"] == 0 and audit["training"] is False)
    require(type(audit["provider_requests"]) is int and 0 < audit["provider_requests"] <= 50)
    days = [day.isoformat(), (day+timedelta(days=1)).isoformat()]
    candidates = [r for r in audit["leagues"] if r["league"] in SCOPE]
    require(len(candidates) == len(SCOPE) and {r["league"] for r in candidates} == set(SCOPE))
    by_day = {d: [] for d in days}
    coverage = []
    seen = set()
    for r in candidates:
        key = r["league"]
        native, season, name = SCOPE[key]
        require(r["provider_id"] == native and r["season_id"] == season)
        require(r["status"] == "RESEARCH_ONLY_FIXTURES_OBSERVED"
                and r["existing_fixture_scope"] is False and r["provider_fixture_query_attempted"] is True)
        require([d["date"] for d in r["dates"]] == days)
        for d in r["dates"]:
            stamp = d["date"]
            rows = d["unmatched_provider_rows"]
            n = d["provider_count"]
            # This audit only exposes unmatched rows. Do not pretend it is complete
            # if the existing bulletin contains any fixture from this new league.
            require(type(n) is int and 0 <= n <= 200 and d["bulletin_count"] == 0
                    and isinstance(rows, list) and len(rows) == n)
            coverage.append(dict(league_id=key, date=stamp, observed_matches=n,
                                 calendar_complete=False))
            for raw in rows:
                mid = raw["id"]
                require(str(UUID(mid)) == mid and mid not in seen)
                seen.add(mid)
                kickoff = datetime.fromisoformat(raw["kickoff"])
                require(kickoff.tzinfo is not None and raw["date"] == stamp
                        and kickoff.astimezone(IST).date().isoformat() == stamp)
                status = STATUSES.get(raw["status"].upper())
                require(status is not None)
                for k in ("home", "away"):
                    require(isinstance(raw[k], str) and 0 < len(raw[k].strip()) <= 150)
                require(raw["home"].strip().casefold() != raw["away"].strip().casefold())
                by_day[stamp].append(dict(id=mid, league_id=key, league_name=name,
                    date=stamp, kickoff_time=kickoff.isoformat(), status=status,
                    home_team=raw["home"], away_team=raw["away"], score=None,
                    fixture_only=True, analysis_available=False, odds_available=False))
    for rows in by_day.values():
        rows.sort(key=lambda r:(r["kickoff_time"],r["id"]))
    return dict(schema="v78/fixture-only-candidate/1", source="Bzzoiro",
                status="LOCAL_REVIEW_ONLY", publishable=False, training=False,
                calendar_complete=False, days=by_day, coverage=coverage,
                source_observed_at=None, r2_writes=0, database_writes=0)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit",required=True,type=Path)
    args=parser.parse_args()
    print(json.dumps(build(json.loads(args.audit.read_text(encoding="utf-8-sig"))),
                     ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
