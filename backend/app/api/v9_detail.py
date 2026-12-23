"""Enrich verified histories, prioritizing interactive requests. No persistent writes."""
from datetime import datetime, timezone
from threading import Lock, Thread
from time import sleep
from functools import lru_cache
from itertools import islice, zip_longest
from os import getenv
import json

import httpx
from app.analysis.v9 import assess, measurements, pair, side_games
from app.analysis.v9_index import INDEX, IST
from app.archive.versioned_archive import scope
from app.core.config import get_settings
from app.jobs.v74_consensus_pilot import BASE, instant, quota, MIN_REMAINING

LIMIT = 420
FIELDS = {'corners':'corner_kicks','yellow':'yellow_cards','red':'red_cards',
          'shots':'total_shots','on_target':'shots_on_target','fouls':'fouls','offsides':'offsides'}


ALIASES = {"corners": ("corners", "corner_count", "total_corners"),
           "yellow": ("yellow_card_count",), "red": ("red_card_count",)}


def _value(side, key, field):
    values = [side[k] for k in (field, *ALIASES.get(key, ())) if side.get(k) is not None]
    if values and all(type(v) is int and v == values[0] for v in values):
        return values[0]


def stats(raw, event):
    if str(raw.get('event_id')) != event:
        raise ValueError('STATS_ID')
    out = {}
    for prefix, block in [('',raw['stats']), ('half_',raw['stats'].get('first_half'))]:
        if not isinstance(block,dict):
            continue
        for key, field in FIELDS.items():
            counts = pair(*[_value(block.get(s) or {}, key, field) for s in ('home','away')])
            if counts is not None:
                out[prefix+key] = counts
    return out


def verify(g, raw):
    from app.api.home_calendar import EXTRA, SEASON, BZZOIRO_LEAGUE_IDS, BZZOIRO_SEASON_IDS
    if g.season == SEASON and g.league in EXTRA:
        league, season = EXTRA[g.league]
    elif g.season == SEASON and g.league == 'tr.1':
        league, season = BZZOIRO_LEAGUE_IDS[g.league], BZZOIRO_SEASON_IDS[g.league, SEASON]
    else:
        league, season = scope(g.league, g.season)
    if (str(raw['id']) != g.event or str(raw['league_id']) != league or str(raw['season_id']) != season
            or instant(raw['event_date']) != instant(g.kickoff)
            or (raw['home_team_id'], raw['away_team_id']) != (g.home_id, g.away_id)
            or str(raw['status']).upper() not in ('FINISHED','FINAL','FT')
            or pair(raw['home_score'], raw['away_score']) != g.score
            or raw.get('extra_time_score') or raw.get('penalty_shootout') or raw.get('replaced_by')):
        raise ValueError('EVENT_CONFLICT')
    half = pair(raw.get('home_score_ht'),raw.get('away_score_ht'))
    if half and all(h<=f for h,f in zip(half,g.score)):
        return {'half_goals':half}
    return {}


class Pause(Exception):
    pass


def request(client, event, suffix):
    with client.stream('GET', BASE+event+'/'+suffix) as r:
        if r.status_code in (401,402,403,429):
            raise Pause
        r.raise_for_status()
        try:
            if quota(r.headers) <= MIN_REMAINING:
                raise Pause
        except ValueError:
            raise Pause from None
        buf = bytearray()
        for block in r.iter_bytes():
            buf.extend(block)
            if len(buf)>2_000_000:
                raise ValueError('SIZE')
        return json.loads(buf)


class Details:
    def __init__(self):
        self.lock = Lock()
        self.pending = {}
        self.retried = set()
        self.cache = {}
        self.background = set()
        self.prefetched = 0
        self.running = False
        self.used = 0
        self.day = None

    def worker(self):
        try:
            token = get_settings().bzzoiro_api_key.get_secret_value()
            with httpx.Client(headers={'Authorization':'Token '+token},timeout=5,follow_redirects=False) as client:
                while True:
                    with self.lock:
                        if not self.pending or self.used >= LIMIT:
                            self.pending.clear()
                            self.running = False
                            return
                        # Finish verified events first so the first teams get usable samples early.
                        key = min(self.pending, key=lambda k: (k[0] in self.background, not k[1]))
                        g = self.pending[key]
                        self.used += 1
                    event, suffix = key
                    try:
                        data = request(client,event,suffix)
                        values = stats(data,event) if suffix else verify(g,data)
                    except Pause:
                        raise
                    except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                        if (key not in self.retried and self.used < LIMIT
                                and (isinstance(exc, httpx.TransportError) or exc.response.status_code >= 500)):
                            self.retried.add(key)
                            sleep(1)
                            continue
                        values = None
                    except Exception:
                        values = None
                    with self.lock:
                        self.pending.pop(key)
                        if event not in self.cache:
                            self.cache[event] = {}
                        if values is not None:
                            self.cache[event].update(values)
                            if not suffix and self.used+len(self.pending)<LIMIT:
                                self.pending[event,'stats/'] = g
                        if (event, 'stats/') not in self.pending:
                            self.background.discard(event)
                    sleep(1)
        except Exception:
            with self.lock:
                self.pending.clear()
                self.running = False
                self.used = LIMIT

    def view(self,samples, *, prefetch=False):
        if not get_settings().bzzoiro_api_key or getenv('MA_ANALIZ_V9_TECH','1') != '1':
            return {}, 'DISABLED'
        today = datetime.now(timezone.utc).date()
        with self.lock:
            if self.day!=today and not self.running:
                self.day,self.used = today,0
                self.cache.clear()
                self.retried.clear()
                self.background.clear()
                self.prefetched = 0
            ids = set()
            waiting = False
            for group in zip_longest(*samples):
                for item in group:
                    if not item:
                        continue
                    g = item[0]
                    if not g.event.isdecimal() or (g.league=='tr.1' and g.season!='2026-2027'):
                        continue
                    ids.add(g.event)
                    if not prefetch:
                        self.background.discard(g.event)
                    if g.event in self.cache or (g.event, '') in self.pending:
                        continue
                    # Allow 150 background games (two calls each). Reserve room
                    # for opened matches and final-score checks. Never raise LIMIT.
                    if prefetch and self.prefetched >= 150:
                        waiting = True
                        continue
                    if len(self.pending) >= (56 if prefetch else 80) or self.used+len(self.pending)>=LIMIT:
                        waiting = True
                        continue
                    self.pending[g.event,''] = g
                    if prefetch:
                        self.background.add(g.event)
                        self.prefetched += 1
            if self.pending and not self.running:
                self.running = True
                Thread(target=self.worker,daemon=True).start()
            active = (waiting and bool(self.pending)) or any(e in ids for e,_ in self.pending)
            return ({e:dict(self.cache[e]) for e in ids if e in self.cache},
                    'LOADING' if active else 'PAUSED' if waiting or self.used>=LIMIT else 'IDLE')


DETAIL = Details()


@lru_cache(maxsize=96)
def model(mid, league, cutoff, ids, size, venue, same, state):
    games,pool,extra,_ = INDEX.snapshot
    selected = [g for g in games if g.day<cutoff and (not same or g.league==league)]
    samples = [list(islice(side_games(selected,p,venue),size)) for p in ids]
    result = assess(mid,league,cutoff,samples,pool)
    if state == "READY":
        from app.analysis.v10_challenger import projection
        result["season_model"] = projection(games, pool, league, cutoff, ids)
    result["meetings"] = [dict(day=g.day, league=g.league, home=g.home, away=g.away, score=g.score)
                          for g in selected if {g.home_id,g.away_id}==set(ids)][:10]
    return samples, result


def report(archive,mid,target,size,venue,same):
    games,pool,extra,state = INDEX.get(archive)
    head = dict(id=mid,state=state,base=len(games),extra=extra,day=target['date'],
                teams=[target[k+'_team'] for k in ('home','away')])
    ids = tuple(target[k+'_provider_team_id'] for k in ('home','away'))
    cutoff = min(target['date'],datetime.now(IST).date().isoformat())
    if not games:
        # Show the selected league while the complete cross-league index warms up.
        from app.api.coupon_models import season_part
        year = int(cutoff[:4]) - int(cutoff[5:7] < '07')
        selected = next((i for i,p in enumerate(archive.parts)
                         if p["league"]==target["league"] and p["season"]==f"{year}-{year+1}"),None)
        if selected is None:
            return head
        try:
            games, pool = season_part(archive,selected)
        except Exception:
            return head
        games = [g for g in games if g.day < cutoff]
        if not games:
            return head
        samples = [list(islice(side_games(games,p,venue),size)) for p in ids]
        output = assess(mid,target["league"],cutoff,samples,pool)
        output["meetings"] = [dict(day=g.day,league=g.league,home=g.home,away=g.away,score=g.score)
                              for g in games if {g.home_id,g.away_id}==set(ids)][:10]
        head.update(base=len(games),state="EXPANDING" if state=="LOADING" else "PARTIAL")
    else:
        samples, output = model(mid,target['league'],cutoff,ids,size,venue,same,state)
    additions, loading = DETAIL.view(samples)
    metrics = [measurements(s,additions) for s in samples]
    return dict(**head,**output,metrics=metrics,technical=loading,cutoff=cutoff,
                latest=games[0].day,training=False,publishable=False)


from datetime import date
from fastapi import HTTPException
from app.api.cup_fixture_display import approved as approved_cup, extend_report
from app.api.daily_prediction import nearby_fixtures
from app.api.r2_daily_bulletin import DOMESTIC_LEAGUES
from app.archive import v72_views
from app.archive.versioned_archive import CUPS
from app.jobs.european_league_r2 import source_block
from app.storage import v6610


def _daily_target(match_id, day, now):
    report = nearby_fixtures(day, now)
    if not any(r["id"] == match_id for r in report["matches"]):
        report = extend_report(report, day, now)
    selected = [r for r in report["matches"] if r["id"] == match_id and r["date"] == day.isoformat()
                and not r.get("schedule_conflict")]
    if len(selected) != 1:
        raise HTTPException(404, "VERIFIED_FIXTURE_NOT_FOUND")
    fixture = selected[0]
    league = fixture["league_id"]
    if league in CUPS or league not in DOMESTIC_LEAGUES:
        # Cups and the V10.8 Bzzoiro feed-scope leagues share one identity gate:
        # approved() re-validates licence scope, provider IDs and the Istanbul day.
        if not v6610.enabled() or not approved_cup(fixture):
            raise HTTPException(403, "BLOCKED_SOURCE_SCOPE")
    elif source_block(league, fixture["season"]):
        raise HTTPException(403, "BLOCKED_SOURCE_SCOPE")
    target = {"league": league, "date": day.isoformat()}
    for side in ("home", "away"):
        name = fixture[side + "_team"]
        native = fixture.get(side+"_provider_team_id")
        if v6610.enabled() and fixture.get("source") == "bzzoiro" and native:
            target[side+"_provider_team_id"] = native
            target[side+"_team"] = name
            continue
        raise HTTPException(409, "TEAM_ID_UNAVAILABLE")
    if target["home_provider_team_id"] == target["away_provider_team_id"]:
        raise HTTPException(409, "AMBIGUOUS_TEAM")
    return target, fixture


def match_insights(match_id: str, day: date | None = None, size: int = 10,
                   venue: str = 'all', competition: str = 'all'):
    from app.api.local_archive import _candidate, visible_archive_match
    from app.api.v751_history_coverage import is_approved_base_pin
    if size not in (5,10,20) or venue not in ('all','home','away') or competition not in ('all','same'):
        raise HTTPException(422,'FILTER')
    archive = _candidate()
    if not archive or not is_approved_base_pin(archive.pin):
        raise HTTPException(503,'INDEX_UNAVAILABLE')
    if day is None:
        target = v72_views.adapt(visible_archive_match(match_id))
    else:
        target, fixture = _daily_target(match_id, day, datetime.now(IST))
        if fixture.get('status') in ('CANCELLED','CANCELED','POSTPONED','UNCONFIRMED','REPLACED'):
            raise HTTPException(409,'FIXTURE_UNAVAILABLE')
        if size == 10 and venue == competition == "all":
            from app.api.saved_analysis import saved, sufficient, combine
            row = saved(match_id, str(day), target["league"], [target["home_team"], target["away_team"]],
                        fixture.get("kickoff_time"), fixture.get("status"))
            if row:
                data = row["report"]
                if sufficient(data):
                    return data
                games, _, _, state = INDEX.get(archive)
                if state == "READY" and len(games) == data["base"]:
                    prior = [g for g in games if g.day < str(day)]
                    samples = [list(islice(side_games(prior, target[s+"_provider_team_id"], "all"), 10))
                               for s in ("home", "away")]
                    extra, technical = DETAIL.view(samples)
                    return combine(data, [measurements(s, extra) for s in samples], technical)
                return dict(data, technical="LOADING" if state == "LOADING" else "IDLE")
    return report(archive,match_id,target,size,venue,competition=='same')
