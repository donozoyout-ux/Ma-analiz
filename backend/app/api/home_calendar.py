"""Seven-day schedule and in-memory season previews. No ledger writes."""
from datetime import date, datetime, timedelta
from threading import Lock
from time import monotonic
from zoneinfo import ZoneInfo

import httpx

from app.api.cup_fixture_display import BASE, IST, SEASON, instant, season_for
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


EXTRA = {"en.2": ("12", "1111"), "nl.1": ("10", "1268")}


def bsd_schedule(today, league, *, preview=False):
    from app.analysis.v9 import Game, pair, examples
    from app.analysis.v10_challenger import projection
    if not get_settings().bzzoiro_api_key:
        raise ValueError("offline")
    native, season = EXTRA[league] if league in EXTRA else (
        BZZOIRO_LEAGUE_IDS[league], BZZOIRO_SEASON_IDS[league, SEASON])
    provider = BzzoiroProvider(base_url=BASE, timeout_seconds=5, daily_request_limit=4, cache_enabled=False)
    start = date(2026, 7, 1) if preview else today-timedelta(days=1)
    rows, games, targets = [], [], []
    try:
        for _ in range(4):
            page = provider.list_events(league_id=native, season_id=season, date_from=start,
                                        date_to=today+timedelta(days=6), limit=200, offset=len(rows))
            if type(page["count"]) is not int or not 0 <= page["count"] <= 800 or len(page["results"])>200:
                raise ValueError("page")
            rows.extend(page["results"])
            if not page["next"]:
                if page["count"] != len(rows):
                    raise ValueError("incomplete")
                break
        else:
            raise ValueError("page_limit")
    finally:
        provider.close()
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
            if preview:
                from app.api.cup_fixture_display import match_id
                status = str(item["status"]).upper()
                if status in ("NOTSTARTED","NS"):
                    status = "NOT_STARTED"
                result[-1].update(source="Bzzoiro", id=match_id(mid), kickoff=local.isoformat(),
                                  status=status, _models={}, _context=(games,teams,native,season,mid))
                if status in ("FT","FINAL","FINISHED"):
                    result[-1]["score"] = pair(item.get("home_score"),item.get("away_score"))
                if str(item["status"]).upper() in {"NOT_STARTED","NOTSTARTED","SCHEDULED","NS"}:
                    targets.append((result[-1], teams, local))
        elif (preview and start <= local.date() < today and str(item["status"]).upper() in {"FINISHED","FT","FINAL"}
              and not item.get("extra_time_score") and not item.get("penalty_shootout")):
            score = pair(item.get("home_score"), item.get("away_score"))
            if score is None:
                continue
            half = pair(item.get("home_score_ht"), item.get("away_score_ht"))
            tech = {"half_goals":half} if half and all(h<=f for h,f in zip(half,score)) else {}
            games.append(Game(str(local.date()), league, item["home_team"], item["away_team"],
                              score, *teams, mid, SEASON, local.isoformat(), tech))
    games.sort(key=lambda g:g.day,reverse=True)
    if preview:
        from app.analysis.v9 import oriented, side_games
        for item in result:
            item["form"] = []
            for team in item["_context"][1]:
                scores = [oriented(*g) for g in list(side_games(games,team,"all"))[:5]]
                item["form"].append(["G" if h>a else "B" if h==a else "M" for h,a in reversed(scores)])
    if targets:
        pool = list(examples([(g.day, g.home_id, g.away_id, *g.score, g.home_id, g.away_id)
                              for g in games], league))
        for entry, ids, kickoff in targets:
            model = projection(games, pool, league, str(today), ids)
            if not model or min(model["through"]) < str(today-timedelta(days=35)):
                continue
            entry["preview"] = model
            entry["kickoff"] = kickoff.isoformat()
            halves = [g for g in games if "half_goals" in g.tech and {g.home_id,g.away_id}.intersection(ids)]
            if len(halves)>=5 and all(sum(i in (g.home_id,g.away_id) for g in halves)>=5 for i in ids):
                first = sum(sum(g.tech["half_goals"]) for g in halves)
                second = sum(sum(g.score) for g in halves)-first
                entry["halves"] = [len(halves), round(first/len(halves),2), round(second/len(halves),2)]
    return result


def load(key, now):
    today = now.date()
    if key in (*EXTRA, "be.1", "tr.1") and get_settings().bzzoiro_api_key:
        try:
            return bsd_schedule(today, key, preview=True)
        except ValueError:
            if key not in EXTRA:
                return bsd_schedule(today,key)
        except Exception:
            if key not in EXTRA:
                raise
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
            from concurrent.futures import ThreadPoolExecutor
            def cached(key):
                saved = SAVED.get(key)
                if not saved or saved[0]!=today or monotonic()>=saved[1]:
                    try:
                        rows = sorted(load(key, now), key=lambda r:(r["day"],r["time"] or "99",r["home"]))
                    except Exception as exc:
                        import logging
                        logging.getLogger(__name__).warning("Calendar unavailable %s (%s)", key, type(exc).__name__)
                        rows = None
                    # Bound provider reads even on failures. The bulletin cache is independent.
                    # A failed fetch must not blank the league for 6h: retry after 15 min
                    # (the same failure window CupDisplayCache uses) so one transient
                    # provider error cannot remove calendar leagues for most of a day.
                    ttl = 21600 if rows is not None else 900
                    SAVED[key] = today, monotonic()+ttl, rows
                rows = SAVED[key][2]
                return key, None if rows is None else [{k:v for k,v in row.items() if not k.startswith("_")} for row in rows]
            with ThreadPoolExecutor(max_workers=2) as executor:
                result.update(executor.map(cached, ("tr.1","nl.1","en.2","be.1")))
        return {"day":str(today), "leagues":result}
