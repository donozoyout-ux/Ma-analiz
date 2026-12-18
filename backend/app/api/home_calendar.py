"""Seven-day homepage schedule only. No archive, prediction, settlement or odds inputs."""
from datetime import date, datetime, timedelta
from threading import Lock
from time import monotonic
from zoneinfo import ZoneInfo

import httpx

from app.api.cup_fixture_display import BASE, CACHE, IST, SEASON, instant, season_for
from app.archive.bzzoiro_reader import BZZOIRO_LEAGUE_IDS, BZZOIRO_SEASON_IDS
from app.core.config import get_settings
from app.providers.bzzoiro import BzzoiroProvider

# OpenFootball football.json (public domain). Times are local to the competition.
OPEN = {"nl.1": ("Netherlands Eredivisie 2026/27", "Europe/Amsterdam", 306),
        "en.2": ("English Championship 2026/27", "Europe/London", 552)}
LOCK = Lock()
SAVED = {}


def fixture(day, home, away, time=None):
    if not all(isinstance(t, str) and t.strip() and len(t) <= 150 for t in (home, away)) or home == away:
        raise ValueError("teams")
    return dict(day=str(day), home=home, away=away, time=time)


def parse_open(key, body, today):
    name, zone, count = OPEN[key]
    rows = body["matches"]
    if body["name"] != name or not isinstance(rows, list) or len(rows) != count:
        raise ValueError("season")
    result, seen = [], set()
    for item in rows:
        day = date.fromisoformat(item["date"])
        pair = item["team1"], item["team2"]
        if pair in seen or season_for(day) != SEASON:
            raise ValueError("identity")
        seen.add(pair)
        if item.get("status", "").upper() in {"POSTPONED", "CANCELLED", "CANCELED"}:
            continue
        clock = None
        if item.get("time"):
            stamp = datetime.strptime(item["date"]+" "+item["time"], "%Y-%m-%d %H:%M")
            local = stamp.replace(tzinfo=ZoneInfo(zone)).astimezone(IST)
            day, clock = local.date(), local.strftime("%H:%M")
        if today <= day < today+timedelta(days=7):
            result.append(fixture(day, *pair, clock))
    return result


def turkey(today):
    # BSD API data license v4 §2, in-app fixture display only. No OpenFootball TR import.
    if not get_settings().bzzoiro_api_key:
        raise ValueError("offline")
    native = BZZOIRO_LEAGUE_IDS["tr.1"]
    season = BZZOIRO_SEASON_IDS["tr.1", SEASON]
    provider = BzzoiroProvider(base_url=BASE, timeout_seconds=5, daily_request_limit=1, cache_enabled=False)
    try:
        page = provider.list_events(league_id=native, season_id=season, date_from=today-timedelta(days=1),
                                    date_to=today+timedelta(days=6), limit=200)
    finally:
        provider.close()
    rows = page["results"]
    if page["next"] or type(page["count"]) is not int or page["count"] != len(rows) or len(rows)>200:
        raise ValueError("page")
    result, seen = [], set()
    for item in rows:
        teams = [item["home_team_id"], item["away_team_id"]]
        mid = str(item["id"])
        if (str(item["league_id"]) != native or str(item["season_id"]) != season or
                not mid.isdecimal() or int(mid)<1 or mid in seen or teams[0]==teams[1] or
                not all(type(t) is int and t>0 for t in teams)):
            raise ValueError("identity")
        seen.add(mid)
        if item.get("replaced_by") or str(item["status"]).upper() in {
                "POSTPONED", "CANCELLED", "CANCELED", "REPLACED", "UNCONFIRMED", "ABANDONED"}:
            continue
        local = instant(item["event_date"]).astimezone(IST)
        if today <= local.date() < today+timedelta(days=7) and season_for(local.date()) == SEASON:
            result.append(fixture(local.date(), item["home_team"], item["away_team"], local.strftime("%H:%M")))
    return result


def load(key, now):
    today = now.date()
    if key=="be.1":
        rows = CACHE.load(today, key, now)
        if rows is None:
            raise ValueError("unavailable")
        return [fixture(r["date"], r["home_team"], r["away_team"],
                        instant(r["kickoff_time"]).astimezone(IST).strftime("%H:%M"))
                for r in rows if r["status"] not in {"POSTPONED","CANCELLED","CANCELED","REPLACED"}]
    if key=="tr.1":
        return turkey(today)
    if key not in OPEN:
        raise ValueError("league")
    response = httpx.get(f"https://raw.githubusercontent.com/openfootball/football.json/master/2026-27/{key}.json",
                         timeout=5, follow_redirects=False)
    response.raise_for_status()
    if len(response.content)>500000:
        raise ValueError("size")
    return parse_open(key, response.json(), today)


def calendar():
    with LOCK:
        now = datetime.now(IST)
        today = now.date()
        result = {}
        if season_for(today) == SEASON:
            for key in ("tr.1","nl.1","en.2","be.1"):
                saved = SAVED.get(key)
                if not saved or saved[0]!=today or monotonic()>=saved[1]:
                    try:
                        rows = sorted(load(key, now), key=lambda r:(r["day"],r["time"] or "99",r["home"]))
                    except Exception:
                        rows = None
                    # Bound provider reads even on failures. Reuse the existing Belgian cache.
                    ttl = 21600 if rows is not None or key=="tr.1" else 900
                    SAVED[key] = today, monotonic()+ttl, rows
                result[key] = SAVED[key][2]
        return {"day":str(today), "leagues":result}
