"""Explicit, local-only three-league coverage pilot. No production IO."""
import argparse
from datetime import datetime
import json
from pathlib import Path

from app.jobs.dynamic_team_history import (
    ISTANBUL, collect, write_isolated, _positive_id,
)
from app.jobs.dynamic_team_identity import resolve
from app.providers.bzzoiro import BzzoiroProvider
from app.providers.base import ProviderFailure

TARGETS = {
    "Portugal": ({"liga portugal betclic", "primeira liga", "liga portugal"}, {"benfica", "sl benfica", "sport lisboa e benfica"}),
    "Netherlands": ({"eredivisie"}, {"psv", "psv eindhoven"}),
    "Scotland": ({"scottish premiership", "premiership"}, {"celtic", "celtic fc"}),
}


def discover(provider):
    leagues = provider.list_leagues()
    result = []
    for country, (league_names, team_names) in TARGETS.items():
        candidates = [row for row in leagues if str(row.get("country")).casefold() == country.casefold()
                      and str(row.get("name")).strip().casefold() in league_names
                      and _positive_id(row.get("id"))]
        entry = {"country": country, "status": "LEAGUE_UNRESOLVED", "candidates": candidates}
        if len(candidates) == 1:
            league = candidates[0]
            league_id = str(league["id"])
            teams = provider.list_teams(league_id=league_id)
            seasons = provider.list_seasons(league_id)
            matches = resolve(provider, league_id, team_names, seasons=seasons,
                              before=datetime.now(ISTANBUL).date(), teams=teams)
            entry["team_catalog_count"] = len(teams)
            entry.update(league_id=league_id, teams=matches, seasons=seasons,
                         status="IDENTITY_DISCOVERED" if len(matches) == 1 else "TEAM_UNRESOLVED")
        result.append(entry)
    return result


def pilot(provider, approvals, output, before):
    discoveries = discover(provider)
    results = []
    for item in discoveries:
        country = item["country"]
        result = {"country": country, "discovery": item, "status": item["status"]}
        if item["status"] == "IDENTITY_DISCOVERED":
            team = item["teams"][0]
            approval = approvals.get(item["league_id"])
            if not approval:
                result["status"] = "LICENSE_REVIEW_REQUIRED"
            else:
                try:
                    report = collect(provider, league_id=item["league_id"], team_id=str(team["id"]),
                                     team_name=team["name"], approval=approval, before=before, window=20,
                                     identity_evidence=team)
                    rows = report["rows"]
                    coverage = {}
                    for size in (5, 10, 20):
                        sample = rows[:size]
                        coverage[str(size)] = {"scores": len(sample),
                            "regulation_verified": sum(r["regulation_verified"] for r in sample)}
                        for field in ("corners", "yellow_cards", "red_cards"):
                            coverage[str(size)][field] = sum(all(type(r.get(side+"_"+field)) is int
                                                               for side in ("home", "away")) for r in sample)
                        coverage[str(size)]["first_half_corners"] = sum(
                            all(type(r.get("first_half_"+side+"_corners")) is int for side in ("home", "away"))
                            for r in sample)
                    result.update(status="ISOLATED_COLLECTED", coverage=coverage,
                                  artifact=write_isolated(report, output))
                except ValueError as exc:
                    result.update(status="VALIDATION_BLOCKED", reason=str(exc))
                except ProviderFailure as exc:
                    result.update(status="PROVIDER_BLOCKED", reason=type(exc).__name__)
                    results.append(result)
                    break
        results.append(result)
    return {"results": results, "quota": provider.quota_status(), "promotion": "NO_GO"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-provider-requests", action="store_true")
    parser.add_argument("--approvals", type=Path)
    parser.add_argument("--output", type=Path, default=Path(".local/v59-pilot"))
    parser.add_argument("--max-requests", type=int, choices=range(1,101), default=85)
    args = parser.parse_args(argv)
    if not args.allow_provider_requests:
        print(json.dumps({"status": "DRY_RUN", "targets": list(TARGETS), "provider_requests": 0}))
        return 0
    approvals = json.loads(args.approvals.read_text()) if args.approvals else {}
    provider = BzzoiroProvider(base_url="https://sports.bzzoiro.com/api/v2/",
                               daily_request_limit=args.max_requests, cache_enabled=False, requests_per_minute=30)
    try:
        report = pilot(provider, approvals, args.output, datetime.now(ISTANBUL).date())
        print(json.dumps(report, ensure_ascii=False))
    finally:
        provider.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
