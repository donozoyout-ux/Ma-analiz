"""V5.9 isolated, opt-in team history collector. No production storage dependencies.

The caller supplies a reviewed provider identity and per-league reuse approval.
No scraping of arbitrary URLs, no scheduler, no web request side effects.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from app.providers.base import ProviderUnavailable
from app.jobs.dynamic_team_identity import event_league, event_side
from app.providers.bzzoiro import BzzoiroProvider

CANDIDATE_LEAGUES = (
    ("Portugal", "Liga Portugal Betclic"), ("Netherlands", "Eredivisie"),
    ("Scotland", "Scottish Premiership"), ("Greece", "Stoiximan Super League"),
    ("Denmark", "Danish Superliga"), ("Norway", "Eliteserien"),
    ("Switzerland", "Super League"), ("Poland", "Ekstraklasa"),
    ("Europe", "Champions League"), ("Europe", "Europa League"),
    ("Europe", "Conference League"),
)
LICENSE_URL = "https://sports.bzzoiro.com/docs/api-license/"
ISTANBUL = ZoneInfo("Europe/Istanbul")
FIELDS = ("corners", "yellow_cards", "red_cards")


def plan_missing(teams, coverage, minimum=20):
    """Pure planning from bulletin names and verified coverage counts."""
    if minimum not in (5, 10, 20):
        raise ValueError("INVALID_WINDOW")
    pending = []
    for team in sorted(set(teams)):
        counts = coverage.get(team, {})
        gaps = {field: max(0, minimum - counts.get(field, 0))
                for field in ("scores", *FIELDS)}
        if any(gaps.values()):
            pending.append({"team": team, "gaps": gaps, "status": "IDENTITY_AND_LICENSE_REVIEW_REQUIRED"})
    return pending


def catalog(provider):
    rows = provider.list_leagues()
    return [{"country": country, "name": name,
             "candidates": [row for row in rows if str(row.get("country", "")).casefold() == country.casefold()
                            and str(row.get("name", "")).casefold() == name.casefold()]}
            for country, name in CANDIDATE_LEAGUES]


def _positive_id(value):
    return isinstance(value, (int, str)) and not isinstance(value, bool) and str(value).isascii() and str(value).isdecimal() and int(value) > 0


def collect(provider, *, league_id, team_id, team_name, approval, before, window=20, identity_evidence=None):
    if window not in (5, 10, 20) or not _positive_id(league_id) or not _positive_id(team_id):
        raise ValueError("INVALID_COLLECTION_SCOPE")
    if not team_name.strip() or len(team_name) > 150:
        raise ValueError("INVALID_TEAM_NAME")
    if not isinstance(approval, dict) or approval.get("source") != "bzzoiro" or approval.get("league_id") != str(league_id) or approval.get("license_url") != LICENSE_URL or approval.get("approved") is not True or not str(approval.get("review_reference") or "").strip():
        raise ValueError("LEAGUE_LICENSE_NOT_APPROVED")
    if not isinstance(before, date) or before > datetime.now(ISTANBUL).date():
        raise ValueError("INVALID_CUTOFF")
    # Resolve explicit provider identity, not fuzzy names or IDs guessed from catalog.
    teams = provider.list_teams(league_id=str(league_id))
    matches = [t for t in teams if str(t.get("id")) == str(team_id)
               and str(t.get("name", "")).strip().casefold() == team_name.strip().casefold()
               and str(t.get("league_id")) == str(league_id)]
    # Discovery evidence is only a candidate; every collected event must
    # independently carry the exact league and team identity.
    if len(matches) != 1 and not (
        isinstance(identity_evidence, dict)
        and identity_evidence.get("evidence") == "LEAGUE_SEASON_EVENT"
        and str(identity_evidence.get("id")) == str(team_id)
        and str(identity_evidence.get("league_id")) == str(league_id)
        and str(identity_evidence.get("name")).casefold() == team_name.casefold()
    ):
        raise ValueError("TEAM_IDENTITY_NOT_VERIFIED")
    events = provider.list_events_all(league_id=str(league_id), team_id=str(team_id),
                                      status="finished", date_from=date(2024, 7, 1),
                                      date_to=before-timedelta(days=1))
    unique = {}
    for raw in events:
        if not isinstance(raw, dict):
            raise ValueError("INVALID_EVENT")
        # Require explicit side IDs and exact league scope from the response.
        # Preserve compatibility with flat side IDs; normalize nested side
        # objects only when their explicit identity is consistent.
        if event_league(raw) is not None and event_league(raw) != str(league_id):
            raise ValueError("EVENT_SCOPE_CONFLICT")
        if any(isinstance(raw.get(side+"_team"), dict) for side in ("home", "away")):
            raw = dict(raw)
            for side in ("home", "away"):
                pid, name = event_side(raw, side)
                if not pid or not name:
                    raise ValueError("EVENT_IDENTITY_CONFLICT")
                raw[side+"_team"], raw[side+"_team_id"] = name, pid
        sides = [raw.get("home_team_id"), raw.get("away_team_id")]
        if not all(_positive_id(x) for x in sides) or str(team_id) not in map(str, sides) or len(set(map(str, sides))) != 2:
            raise ValueError("EVENT_IDENTITY_CONFLICT")
        match = provider.normalize_event(raw)
        if not _positive_id(match.get("provider_match_id")) or match.get("league_id") != str(league_id):
            raise ValueError("EVENT_SCOPE_CONFLICT")
        if match.get("status") != "FINISHED":
            continue
        day = match["kickoff_utc"].astimezone(ISTANBUL).date()
        if not date(2024, 7, 1) <= day < before:
            continue
        if any(type(raw.get(k)) is not int or raw[k] < 0 for k in ("home_score", "away_score")):
            continue
        # Only normal-time scores where the provider explicitly proves that fact.
        # Cup finals with extra time / penalties must not masquerade as regulation.
        match["regulation_verified"] = raw.get("regulation_verified") is True
        match["home_provider_team_id"], match["away_provider_team_id"] = map(int, sides)
        match["source_url"] = "https://sports.bzzoiro.com/api/v2/events/" + match["provider_match_id"] + "/"
        key = match["provider_match_id"]
        signature = (match["kickoff_utc"], *sides, match["home_score"], match["away_score"])
        if key in unique and unique[key][0] != signature:
            raise ValueError("DUPLICATE_EVENT_CONFLICT")
        unique.setdefault(key, (signature, match))
    ordered = sorted((v[1] for v in unique.values()),
                     key=lambda m: (m["kickoff_utc"], m["provider_match_id"]), reverse=True)
    rows = []
    for match in ordered[:window]:
        try:
            payload = provider.get_event_statistics(match["provider_match_id"])
        except ProviderUnavailable:
            payload = None
        if payload is not None:
            if str(payload.get("event_id")) != match["provider_match_id"]:
                raise ValueError("STATISTICS_EVENT_CONFLICT")
            match = provider.enrich_from_statistics(match, payload)
        rows.append(match)
    coverage = {"scores": len(rows), "regulation_verified": sum(m["regulation_verified"] for m in rows)}
    coverage.update({field: sum(all(type(m.get(side+"_"+field)) is int for side in ("home", "away"))
                                 for m in rows) for field in FIELDS})
    return {"schema": "dynamic-team-history-isolated-v1", "team": team_name,
            "team_id": str(team_id), "league_id": str(league_id), "cutoff": before.isoformat(),
            "source": "bzzoiro", "license_review": approval, "coverage": coverage,
            "requested": window, "rows": rows, "promotion": "NO_GO"}


def write_isolated(report, directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    data = json.dumps(report, default=lambda value: value.isoformat(), sort_keys=True,
                      ensure_ascii=False, allow_nan=False).encode("utf-8")
    digest = hashlib.sha256(data).hexdigest()
    path = directory / (digest + ".json")
    try:
        with path.open("xb") as handle:
            handle.write(data)
    except FileExistsError:
        if path.read_bytes() != data:
            raise ValueError("ISOLATED_HASH_CONFLICT")
    return {"path": str(path), "sha256": digest, "bytes": len(data)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", action="store_true")
    parser.add_argument("--league-id")
    parser.add_argument("--team-id")
    parser.add_argument("--team-name")
    parser.add_argument("--approval-file", type=Path)
    parser.add_argument("--before", type=date.fromisoformat, default=datetime.now(ISTANBUL).date())
    parser.add_argument("--window", type=int, choices=(5, 10, 20), default=20)
    parser.add_argument("--max-requests", type=int, choices=range(1, 101), default=50)
    parser.add_argument("--output", type=Path, default=Path(".local/dynamic-team-history"))
    parser.add_argument("--allow-provider-requests", action="store_true")
    args = parser.parse_args(argv)
    if not args.allow_provider_requests:
        print(json.dumps({"status": "DRY_RUN", "provider_requests": 0, "production_writes": 0}))
        return 0
    if not args.catalog and not all((args.league_id, args.team_id, args.team_name, args.approval_file)):
        parser.error("collection requires explicit league, team and approval")
    approval = json.loads(args.approval_file.read_text()) if not args.catalog else None
    provider = BzzoiroProvider(base_url="https://sports.bzzoiro.com/api/v2/",
                               daily_request_limit=args.max_requests, cache_enabled=False,
                               requests_per_minute=30)
    try:
        if args.catalog:
            print(json.dumps(catalog(provider), ensure_ascii=False))
        else:
            report = collect(provider, league_id=args.league_id, team_id=args.team_id,
                             team_name=args.team_name, approval=approval, before=args.before,
                             window=args.window)
            print(json.dumps({**write_isolated(report, args.output), "coverage": report["coverage"],
                              "promotion": "NO_GO"}, ensure_ascii=False))
    finally:
        provider.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
