"""Score-first historical staging and read-only R2 inventory. Never publishes."""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import re
import unicodedata

from app.jobs.dynamic_team_history import write_isolated, LICENSE_URL, ISTANBUL
from app.jobs.dynamic_team_identity import event_league, event_side, positive_id

TARGET = 50000
LEAGUES = ("en.pl", "es.1", "de.bl1", "it.1", "fr.1", "be.1", "tr.1",
           "pt.1", "nl.1", "sco.1", "uefa.cl", "uefa.el", "uefa.ecl",
           "at.1", "cz.1", "gr.1", "ch.1", "dk.1", "no.1", "pl.1", "se.1")
FILES = {"en.pl": "en.1", "de.bl1": "de.1", "sco.1": "sco.1"}
MAX_SOURCE_BYTES = 4_000_000
PARTITION = re.compile(r"(?:^|/)season=(\d{4}-\d{4})/league=([^/]+)(?:/|$)")


def name(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("TEAM_NAME")
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def pair(value):
    return isinstance(value, (list, tuple)) and len(value) == 2 and all(type(n) is int and n >= 0 for n in value)


def match_key(league, season, day, home, away):
    day = date.fromisoformat(str(day)[:10]).isoformat()
    return (league, season, day, name(home), name(away))


def coverage(row):
    score = row.get("regulation")
    if score is None:
        score = [row.get("home_score"), row.get("away_score")]
    result = {"score": tuple(score) if pair(score) else None}
    for field in ("corners", "yellow_cards", "red_cards"):
        values = row.get(field)
        if values is None:
            values = [row.get("home_"+field), row.get("away_"+field)]
        result[field] = tuple(values) if pair(values) else None
    return result


from app.jobs.v511_inventory import inventory


def plan():
    return {"target": TARGET, "candidate_leagues": LEAGUES, "start": "2020-07-01",
            "source_order": ["openfootball_score_observations", "bzzoiro_score_observations", "technical_gap_enrichment"],
            "season_policy": "Discover actual seasons; calendar-year leagues require separate review",
            "promotion": "NO_GO", "provider_requests": 0}


def openfootball_rows(payload, league, year, expected_name, revision):
    if league not in LEAGUES or not 2020 <= year <= datetime.now(ISTANBUL).year:
        raise ValueError("SCOPE")
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError("PIN_REQUIRED")
    if not isinstance(payload, dict) or payload.get("name") != expected_name or not isinstance(payload.get("matches"), list):
        raise ValueError("SOURCE_HEADER")
    season = f"{year}-{year+1}"
    rows = {}
    for raw in payload["matches"]:
        day = date.fromisoformat(raw["date"])
        if not date(year,7,1) <= day < date(year+1,7,1):
            raise ValueError("SOURCE_DATE")
        if day >= datetime.now(ISTANBUL).date():
            continue
        key = match_key(league, season, day, raw["team1"], raw["team2"])
        if key[-1] == key[-2]:
            raise ValueError("TEAM_IDENTITY")
        ft = (raw.get("score") or {}).get("ft")
        if ft is None:
            continue
        if not pair(ft):
            raise ValueError("SCORE_SCHEMA")
        row = {"league": league, "season": season, "date": day.isoformat(),
               "home_team": raw["team1"], "away_team": raw["team2"],
               "reported_score": ft, "source": "openfootball", "source_revision": revision,
               "source_licence": "CC0-1.0", "final_confirmed": False, "regulation_verified": False}
        if key in rows and rows[key] != row:
            raise ValueError("SCORE_CONFLICT")
        rows[key] = row
    return list(rows.values())


def fetch_openfootball(league, year, approval):
    import httpx
    if not isinstance(approval, dict) or approval.get("source") != "openfootball" or approval.get("league") != league or approval.get("year") != year or approval.get("licence") != "CC0-1.0" or approval.get("approved") is not True or not approval.get("review_reference"):
        raise ValueError("SOURCE_REVIEW_REQUIRED")
    revision = approval.get("revision", "")
    if not re.fullmatch(r"[a-f0-9]{40}", revision) or league not in LEAGUES or not 2020 <= year <= datetime.now(ISTANBUL).year:
        raise ValueError("SCOPE")
    url = f"https://raw.githubusercontent.com/openfootball/football.json/{revision}/{year}-{str(year+1)[-2:]}/{FILES.get(league,league)}.json"
    with httpx.stream("GET", url, timeout=30, follow_redirects=False) as response:
        response.raise_for_status()
        data = bytearray()
        for chunk in response.iter_bytes():
            if len(data)+len(chunk) > MAX_SOURCE_BYTES:
                raise ValueError("SOURCE_SIZE")
            data.extend(chunk)
    rows = openfootball_rows(json.loads(data), league, year, approval["expected_name"], revision)
    return {"source": "openfootball", "source_url": url, "raw_sha256": hashlib.sha256(data).hexdigest(),
            "rows": rows, "promotion": "NO_GO"}


def bzzoiro_scores(provider, league, season, before, approval):
    if not positive_id(league) or not positive_id(season) or not isinstance(approval, dict) or approval.get("source") != "bzzoiro" or approval.get("league_id") != league or approval.get("season_id") != season or approval.get("scope") != "isolated_score_history" or approval.get("approved") is not True or approval.get("license_url") != LICENSE_URL or not approval.get("review_reference"):
        raise ValueError("SOURCE_REVIEW_REQUIRED")
    meta = [s for s in provider.list_seasons(league) if str(s.get("id")) == season and str(s.get("league_id")) == league]
    if len(meta) != 1:
        raise ValueError("SEASON_SCOPE")
    start = max(date(2020,7,1), date.fromisoformat(meta[0]["start_date"]))
    end = min(before, date.fromisoformat(meta[0]["end_date"]))
    if end < start or before >= datetime.now(ISTANBUL).date():
        raise ValueError("DATE_SCOPE")
    rows = {}
    for raw in provider.list_events_all(league_id=league, season_id=season, status="finished", date_from=start, date_to=end):
        nested = raw.get("season")
        ids = [v for v in (raw.get("season_id"), nested.get("id") if isinstance(nested,dict) else None) if v is not None]
        if event_league(raw) != league or not ids or any(str(v)!=season for v in ids):
            raise ValueError("EVENT_SCOPE")
        payload = dict(raw)
        sides = []
        for side in ("home","away"):
            pid, team = event_side(raw,side)
            if not pid:
                raise ValueError("TEAM_IDENTITY")
            sides.append(pid)
            payload[side+"_team"] = team
        if sides[0] == sides[1] or not pair([raw.get("home_score"),raw.get("away_score")]):
            raise ValueError("EVENT_SCORE_OR_TEAM")
        row = provider.normalize_event(payload)
        mid = row["provider_match_id"]
        day = row["kickoff_utc"].astimezone(ISTANBUL).date()
        if not positive_id(mid) or row["status"] != "FINISHED" or not start <= day <= end:
            raise ValueError("EVENT_STATUS_DATE")
        row["home_provider_team_id"], row["away_provider_team_id"] = map(int,sides)
        row["regulation_verified"] = raw.get("regulation_verified") is True
        row["independent_final_verified"] = False
        row.pop("observed_at",None)
        if mid in rows and rows[mid] != row:
            raise ValueError("EVENT_CONFLICT")
        rows[mid] = row
    return {"source": "bzzoiro", "league": league, "season": season, "rows": list(rows.values()), "promotion": "NO_GO"}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--inventory", action="store_true")
    p.add_argument("--allow-r2-read", action="store_true")
    p.add_argument("--source", choices=("openfootball","bzzoiro"))
    p.add_argument("--allow-provider-requests", action="store_true")
    p.add_argument("--approval", type=Path)
    p.add_argument("--league")
    p.add_argument("--year", type=int)
    p.add_argument("--season")
    p.add_argument("--before", type=date.fromisoformat, default=date(2026,12,7))
    p.add_argument("--max-requests", type=int, default=20)
    p.add_argument("--max-reads", type=int, default=20000)
    p.add_argument("--output", type=Path, default=Path(".local/v511"))
    a = p.parse_args(argv)
    if a.inventory:
        if not a.allow_r2_read or not 1 <= a.max_reads <= 20000:
            p.error("explicit R2 read approval and read cap required")
        from app.storage.r2 import R2ObjectStore
        store = R2ObjectStore()
        try:
            report = inventory(store, max_reads=a.max_reads)
        finally:
            store.client.close()
    elif a.source and a.allow_provider_requests:
        if not a.approval or not a.league:
            p.error("reviewed source approval required")
        approval = json.loads(a.approval.read_text())
        if a.source == "openfootball":
            if a.year is None:
                p.error("year required")
            report = fetch_openfootball(a.league,a.year,approval)
        else:
            if not a.season or not 1 <= a.max_requests <= 500:
                p.error("season and request cap required")
            from app.providers.bzzoiro import BzzoiroProvider
            provider = BzzoiroProvider(base_url="https://sports.bzzoiro.com/api/v2/", daily_request_limit=a.max_requests, cache_enabled=False, requests_per_minute=30)
            try:
                report = bzzoiro_scores(provider,a.league,a.season,a.before,approval)
            finally:
                provider.close()
    else:
        print(json.dumps(plan()))
        return 0
    artifact = write_isolated(report,a.output)
    print(json.dumps({"artifact":artifact, "summary":{k:v for k,v in report.items() if k!="rows"}, "rows":len(report.get("rows",[]))},default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
