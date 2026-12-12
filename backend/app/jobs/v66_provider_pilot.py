"""One-match, read-only Bundesliga provider pilot.

Queries existing OpenLigaDB and Bzzoiro adapters. Never writes to a ledger,
R2 or SQL. Agreement between two endpoints is not proof of independent
upstream provenance. Technical statistics remain single-source observations.
"""
from argparse import ArgumentParser
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from os import getenv
from zoneinfo import ZoneInfo

from app.archive.bzzoiro_reader import BZZOIRO_LEAGUE_IDS, BZZOIRO_SEASON_IDS
from app.archive.team_identity import resolve_verified_team_id
from app.jobs.european_league_r2 import source_block
from app.providers.bzzoiro import BzzoiroProvider
from app.providers.openligadb import OpenLigaDBProvider
from app.storage.r2_daily import canonical

IST = ZoneInfo("Europe/Istanbul")
LEAGUE = "de.bl1"
SEASON = "2026-2027"
TECH = ("corners", "yellow_cards", "red_cards", "first_half_corners")


def team_pair(row):
    pair = tuple(resolve_verified_team_id(LEAGUE, row[k]) for k in ("home_team", "away_team"))
    if None in pair or pair[0] == pair[1]:
        raise ValueError("SOURCE_TEAM_ID_UNVERIFIED")
    return pair


def score_pair(row):
    score = row["score"] if "score" in row else (row["home_score"], row["away_score"])
    if not isinstance(score, (tuple, list)) or len(score) != 2 or any(type(n) is not int or n < 0 for n in score):
        raise ValueError("SOURCE_SCORE_UNAVAILABLE")
    return list(score)


def fingerprint(value):
    # JSON-normalized response fields; not a hash of the HTTP wire bytes.
    return sha256(canonical(value)).hexdigest()


def pilot(openliga, bzzoiro, day, native_id, *, clock=lambda: datetime.now(timezone.utc)):
    now = clock()
    if now.utcoffset() is None or not 0 <= (now.astimezone(IST).date()-day).days <= 3:
        raise ValueError("PILOT_DAY_OUT_OF_WINDOW")
    if not native_id.isdecimal() or not date(2026,7,1) <= day <= date(2027,6,30) or source_block(LEAGUE, SEASON):
        raise ValueError("PILOT_SCOPE")
    matches = openliga.get_competition_window("bl1", day, day)
    matches = [m for m in matches if m["provider_match_id"] == native_id]
    if len(matches) != 1:
        raise ValueError("OPENLIGA_FIXTURE_NOT_UNIQUE")
    a = matches[0]
    kickoff = a["start_time"]
    if (a["league_id"] != LEAGUE or a["season"] != SEASON or kickoff.utcoffset() is None
            or kickoff.astimezone(IST).date() != day or kickoff >= now
            or a["status"] != "FINISHED"):
        raise ValueError("OPENLIGA_FINAL_NOT_AVAILABLE")
    teams = team_pair(a)
    score = score_pair(a)
    # UTC date range covers the Istanbul date, and pagination is deliberately refused.
    utc_day = kickoff.astimezone(timezone.utc).date()
    page = bzzoiro.list_events(league_id=BZZOIRO_LEAGUE_IDS[LEAGUE],
        season_id=BZZOIRO_SEASON_IDS[LEAGUE, SEASON], date_from=utc_day,
        date_to=utc_day, limit=100)
    if page.get("next") or len(page["results"]) > 100:
        raise ValueError("BZZOIRO_PAGE_LIMIT")
    candidates = []
    for raw in page["results"]:
        if not isinstance(raw, dict):
            raise ValueError("BZZOIRO_ROW_INVALID")
        row = bzzoiro.normalize_event(raw)
        if (row["league_id"] != BZZOIRO_LEAGUE_IDS[LEAGUE] or
                row["season"] != BZZOIRO_SEASON_IDS[LEAGUE, SEASON] or row["kickoff_utc"] != kickoff):
            continue
        try:
            same = team_pair(row) == teams
        except ValueError:
            same = False
        if same:
            candidates.append(row)
    if len(candidates) != 1:
        raise ValueError("BZZOIRO_FIXTURE_NOT_UNIQUE")
    bid = candidates[0]["provider_match_id"]
    if not bid.isdecimal():
        raise ValueError("BZZOIRO_ID_INVALID")
    raw = bzzoiro.get_event(bid)
    b = bzzoiro.normalize_event(raw)
    if (b["provider_match_id"] != bid or b["league_id"] != BZZOIRO_LEAGUE_IDS[LEAGUE]
            or b["season"] != BZZOIRO_SEASON_IDS[LEAGUE, SEASON] or b["kickoff_utc"] != kickoff
            or team_pair(b) != teams or "status" not in raw or b["status"] not in {"FINISHED", "FINAL", "FT"}):
        raise ValueError("BZZOIRO_FINAL_SCOPE_CONFLICT")
    if score_pair(b) != score:
        raise ValueError("SOURCE_SCORE_CONFLICT")
    stats = bzzoiro.get_event_statistics(bid)
    if str(stats.get("event_id")) != bid:
        raise ValueError("BZZOIRO_STATISTICS_ID_UNVERIFIED")
    enriched = bzzoiro.enrich_from_statistics(b, stats)
    fields = {}
    for field in TECH:
        keys = (("first_half_home_corners", "first_half_away_corners") if field == "first_half_corners"
                else ("home_"+field, "away_"+field))
        values = [enriched.get(k) for k in keys]
        fields[field] = values if all(type(n) is int and n >= 0 for n in values) else None
    end = clock()
    if end < now:
        raise ValueError("PILOT_CLOCK")
    open_projection = {"id": native_id, "league": LEAGUE, "season": SEASON,
                       "teams": teams, "kickoff": kickoff.isoformat(), "score": score,
                       "status": a["status"]}
    return {"status": "TWO_ENDPOINTS_AGREE_SOURCE_REPORTED", "day": day.isoformat(),
            "kickoff": kickoff.isoformat(), "home_team": a["home_team"], "away_team": a["away_team"],
            "score": score, "technical": fields, "referee": b.get("referee"),
            "technical_status": "SINGLE_SOURCE_NOT_INDEPENDENTLY_VERIFIED",
            "observed_at": end.isoformat(), "sources": [
                {"source": "OpenLigaDB", "native_id": native_id, "sha256": fingerprint(open_projection),
                 "hash_kind": "NORMALIZED_PROJECTION"},
                {"source": "Bzzoiro", "native_id": bid, "sha256": fingerprint(raw),
                 "stats_sha256": fingerprint(stats), "hash_kind": "CANONICAL_RESPONSE_JSON"}],
            "independent_upstream_verified": False, "publishable": False,
            "production_r2_write": 0, "production_sql_write": 0, "promotion": "NO_GO"}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--day", type=date.fromisoformat, required=True)
    parser.add_argument("--openliga-id", required=True)
    parser.add_argument("--read-providers", action="store_true", required=True)
    args = parser.parse_args()
    key = getenv("BZZOIRO_API_KEY")
    if not key:
        print(json.dumps({"status": "BLOCKED", "reason": "BZZOIRO_API_KEY_REQUIRED"}))
        return 1
    try:
        # One OpenLigaDB attempt; at most three Bzzoiro requests, no stale cache.
        with OpenLigaDBProvider(max_retries=1, timeout_seconds=5) as openliga:
            bzz = BzzoiroProvider(base_url="https://sports.bzzoiro.com/api/v2/", api_key=key,
                                  daily_request_limit=3, requests_per_minute=30,
                                  cache_enabled=False, timeout_seconds=5)
            try:
                report = pilot(openliga, bzz, args.day, args.openliga_id)
            finally:
                bzz.close()
        print(json.dumps(report, ensure_ascii=True))
        return 0
    except Exception as exc:
        print(json.dumps({"status": "BLOCKED", "error_type": type(exc).__name__,
                          "publishable": False, "promotion": "NO_GO"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
