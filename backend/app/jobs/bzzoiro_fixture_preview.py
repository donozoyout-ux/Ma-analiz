"""Explicit, bounded fixture collection rehearsal. No DB/R2 writes or automatic calls."""
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

from app.jobs.european_league_r2 import source_block

LEAGUES = ("de.bl1", "en.pl", "es.1", "it.1", "fr.1", "be.1", "tr.1",
           "uefa.cl", "uefa.el", "uefa.ecl")
REFERENCE = "https://sports.bzzoiro.com/docs/api-license/"
LICENCE = "Bzzoiro API Data Usage and License v4.0"
ISTANBUL = ZoneInfo("Europe/Istanbul")


def preview(day, mappings, policy, *, provider=None, allow_requests=False, max_requests=20):
    """Mappings must be reviewed native league/season IDs, not guessed names.

    Default is a zero-call plan. An explicitly supplied provider and authorization
    are required for a read-only rehearsal. No application startup or route invokes it.
    """
    if not 1 <= max_requests <= 20:
        raise ValueError("INVALID_REQUEST_BUDGET")
    end = day + timedelta(days=13)
    year = day.year if day.month >= 7 else day.year - 1
    season = f"{year}-{year + 1}"
    if end >= day.replace(year=year+1, month=7, day=1):
        raise ValueError("WINDOW_CROSSES_SEASON")
    approved = (policy.get("approved") is True and policy.get("provider") == "bzzoiro"
                and "matches" in policy.get("datasets", []) and policy.get("reference") == REFERENCE
                and policy.get("licence") == LICENCE and bool(policy.get("attribution")))
    if allow_requests and provider is None:
        raise ValueError("EXPLICIT_PROVIDER_REQUIRED")
    calls = 0
    coverage, matches = [], []
    used_ids = set()
    for league in LEAGUES:
        item = {"league_id": league, "matches": None}
        coverage.append(item)
        mapping = mappings.get(league, {})
        native = str(mapping.get("league_id", ""))
        native_season = str(mapping.get("season_id", ""))
        if not approved or (league in LEAGUES[:7] and source_block(league, season)):
            item["status"] = "SOURCE_BLOCKED"
            continue
        if (mapping.get("reviewed") is not True or mapping.get("season") != season
                or not native.isdecimal() or not native_season.isdecimal()
                or sum(str(m.get("league_id", "")) == native for m in mappings.values()) != 1):
            item["status"] = "MAPPING_UNVERIFIED"
            continue
        if not allow_requests:
            item["status"] = "PLANNED"
            continue
        collected = {}
        offset = 0
        try:
            while True:
                if calls >= max_requests:
                    raise RuntimeError("REQUEST_BUDGET")
                calls += 1
                page = provider.list_events(league_id=native, season_id=native_season,
                    date_from=day-timedelta(days=1), date_to=end+timedelta(days=1), limit=200, offset=offset)
                rows = page["results"]
                if not isinstance(rows, list) or len(rows) > 200:
                    raise ValueError("INVALID_PAGE")
                for raw in rows:
                    row = provider.normalize_event(raw)
                    identifier = row["provider_match_id"]
                    kickoff = row["kickoff_utc"]
                    if (not identifier.isdecimal() or identifier in collected or identifier in used_ids
                            or str(row["league_id"]) != native or str(row["season"]) != native_season
                            or kickoff.utcoffset() is None or row["home_team"] == row["away_team"]):
                        raise ValueError("FIXTURE_SCOPE_OR_ID_CONFLICT")
                    collected[identifier] = {"id": str(uuid5(NAMESPACE_URL, f"ma-analiz/bzzoiro/match/{identifier}")),
                        "provider": "bzzoiro", "provider_match_id": identifier, "league_id": league,
                        "season": season, "home_team": row["home_team"], "away_team": row["away_team"],
                        "start_time": kickoff.astimezone(timezone.utc).isoformat(),
                        "source_observed_at": row["observed_at"].isoformat(),
                        "source_url": f"https://sports.bzzoiro.com/api/v2/events/{identifier}/",
                        "source_status": row["status"], "score": None, "verified_at": None,
                        "licence": LICENCE, "licence_url": REFERENCE}
                offset += len(rows)
                if not page["next"]:
                    if type(page["count"]) is not int or page["count"] != offset:
                        raise ValueError("INCOMPLETE_PAGE_COUNT")
                    break
                if not rows:
                    raise ValueError("EMPTY_CONTINUATION")
            used_ids.update(collected)
            scoped = [row for row in collected.values() if day <=
                datetime.fromisoformat(row["start_time"]).astimezone(ISTANBUL).date() <= end]
            matches.extend(scoped)
            item.update(status="SOURCE_FIXTURES_AVAILABLE" if scoped else "SOURCE_CONFIRMED_EMPTY",
                        matches=len(scoped))
        except Exception:
            item["status"] = "SOURCE_UNAVAILABLE"
    return {"mode": "READ_ONLY_REHEARSAL" if allow_requests else "DRY_RUN",
            "day": day.isoformat(), "end": end.isoformat(), "season": season,
            "api_calls": calls, "coverage": coverage, "matches": matches,
            "production_writes": False}
