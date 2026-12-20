"""Read-only coupon projections. No ticket or wallet data enters the backend."""
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from itertools import islice
from threading import Lock
from time import monotonic

import httpx

from app.analysis.v9 import Game, assess, side_games, pair, measurements
from app.analysis.v9_index import IST, base_part
from app.api.home_calendar import EXTRA
from app.api.cup_fixture_display import NAMES, approved, extend_report, match_id, SEASON, BASE, FINAL
from app.api.daily_prediction import nearby_fixtures
from app.api.v751_history_coverage import is_approved_base_pin
from app.archive.versioned_archive import scope
from app.core.config import get_settings
from app.jobs.v74_consensus_pilot import instant, quota, MIN_REMAINING


@lru_cache(maxsize=24)
def season_part(archive, i):
    games, rows = base_part(archive.parts[i],archive.partition(i),datetime.now(timezone.utc))
    return sorted(games,key=lambda g:g.day,reverse=True), rows[::-1]


@lru_cache(maxsize=256)
def forecast(uid, league, cutoff, home, away):
    from app.api.local_archive import _candidate
    archive = _candidate()
    if not archive or not is_approved_base_pin(archive.pin):
        return None
    games,pool = [],[]
    for i, part in sorted(enumerate(archive.parts),key=lambda x:x[1]["season"],reverse=True):
        if part["league"] != league:
            continue
        part_games, part_rows = season_part(archive,i)
        games.extend(part_games)
        pool.extend(part_rows)
        if all(sum(g.day < cutoff and pid in (g.home_id,g.away_id) for g in games)>=10 for pid in (home,away)):
            break
    prior = [g for g in games if g.league == league and g.day < cutoff]
    samples = [list(islice(side_games(prior, pid, 'all'),10)) for pid in (home,away)]
    if min(map(len,samples)) < 5:
        return None
    data = assess(uid, league, cutoff, samples, [row for row in pool if row[1]==league])
    return dict(_samples=samples, sample=data['sample'], simulation=data['simulation'],
                similar=len(data['similar']), latest=[s[0][0].day for s in samples])


def cached_metrics(samples):
    # Only verified events already in memory enter these measurements.
    from app.api.v9_detail import DETAIL
    with DETAIL.lock:
        extra = {g.event: dict(DETAIL.cache.get(g.event, {})) for sample in samples for g, _ in sample}
    groups = [measurements(sample, extra) for sample in samples]
    for i, sample in enumerate(samples):
        corners = []
        for game, side in sample:
            counts = game.tech.get("corners", extra.get(game.event, {}).get("corners"))
            if counts is not None:
                # Home history uses own corners, away history uses the opponent's, and vice versa.
                corners.append(counts if i == side else counts[::-1])
        if len(corners) >= 5:
            for j, key in enumerate(("home_corners", "away_corners")):
                groups[i][key] = dict(n=len(corners), over4=sum(c[j] > 4 for c in corners)/len(corners))
    return groups


def prepare_today(rows, now):
    """Interleave teams across the whole bulletin, including the last fixtures."""
    from app.api.season_display import lookup
    from app.api.v9_detail import DETAIL
    windows = []
    for f in rows:
        if (f["league_id"] not in ("en.2", "nl.1", "tr.1") or f.get("schedule_conflict")
                or f.get("score") is not None or f["status"] not in ("SCHEDULED","TIMED","NOT_STARTED","UPCOMING")
                or f["date"] != str(now.date()) or instant(f["kickoff_time"]) <= now):
            continue
        found = lookup(f["id"], f["date"])
        if not found or found[0] != f["league_id"]:
            continue
        games, ids, *_ = found[1]["_context"]
        for team in ids:
            sample = list(islice(side_games(games, team, "all"), 6))
            if len(sample) >= 5:
                windows.append(sample)
    return DETAIL.view(windows, prefetch=True)[1] if windows else "IDLE"


def models(day):
    from app.api.local_archive import _candidate
    now = datetime.now(IST)
    archive = _candidate()
    if not archive or not is_approved_base_pin(archive.pin):
        return dict(state='ERROR',items=[])
    report = extend_report(nearby_fixtures(day,now),day,now)
    items = []
    for f in report['matches']:
        if (not approved(f) or f.get('schedule_conflict') or f.get('score') is not None
                or f.get('regulation') is not None or f['date']!=day.isoformat()
                or f.get('status') not in ('NOT_STARTED','TIMED','UPCOMING','SCHEDULED')
                or instant(f['kickoff_time']) <= now):
            continue
        result = forecast(f['id'],f['league_id'],now.date().isoformat(),
                          f['home_provider_team_id'],f['away_provider_team_id'])
        if result:
            result = dict(result)
            result["metrics"] = cached_metrics(result.pop("_samples"))
            items.append(dict(id=f['id'],league=f['league_id'],home=f['home_team'],away=f['away_team'],
                              kickoff=f['kickoff_time'], **result))
    from app.api.season_display import additional,lookup,detail
    calendar = additional(str(day),report["matches"])
    technical = prepare_today(calendar, now) if day == now.date() else "IDLE"
    for f in calendar:
        if f["league_id"] not in EXTRA or not f.get("calendar_model") or instant(f["kickoff_time"])<=now:
            continue
        found = lookup(f["id"],str(day))
        if not found:
            continue
        model = detail(f["id"], *found, {}, True, enrich=False)
        if model.get("simulation"):
            items.append(dict(id=f["id"],league=f["league_id"],home=f["home_team"],away=f["away_team"],
                kickoff=f["kickoff_time"],metrics=model["metrics"],simulation=model["simulation"],sample=model["sample"],
                latest=model["season_model"]["through"],similar=len(model["similar"])))
    return dict(state='READY',technical=technical,items=items)


def final_rows(payload, league, day, now):
    native,season = EXTRA[league] if league in EXTRA else scope(league,SEASON)
    rows = payload['results']
    if payload.get('next') or payload['count']!=len(rows) or len(rows)>200:
        return {}
    seen, out = set(), {}
    for r in rows:
        if type(r.get('id')) is not int or r['id']<=0:
            continue
        uid = match_id(r['id'])
        if uid in seen:
            return {}
        seen.add(uid)
        score = pair(r.get('home_score'),r.get('away_score'))
        if (str(r.get('league_id'))!=native or str(r.get('season_id'))!=season
                or str(r.get('status')).upper() not in FINAL or score is None
                or r.get('replaced_by') or r.get('penalty_shootout') is not None
                or r.get('extra_time_score') is not None):
            continue
        kick = instant(r['event_date'])
        if kick.astimezone(IST).date()!=day or kick+timedelta(hours=3)>now:
            continue
        half = pair(r.get('home_score_ht'), r.get('away_score_ht'))
        if half and any(h > f for h, f in zip(half, score)):
            half = None
        out[uid] = dict(id=uid,league=league,home=r['home_team'],away=r['away_team'],
                        kickoff=kick.isoformat(),score=score,source='BZZOIRO_FINAL')
        if half:
            out[uid]['half'] = half
        ids = (r.get('home_team_id'), r.get('away_team_id'))
        if all(type(i) is int and i > 0 for i in ids) and ids[0] != ids[1]:
            out[uid]['_game'] = Game(str(day), league, r['home_team'], r['away_team'], score,
                                     *ids, str(r['id']), SEASON, kick.isoformat())
    return out


_lock = Lock()
_cache = {}
_budget_day = None
_used = 0
LIMIT = 80


def result(uid, league, day, technical=False):
    row = dict(_result(uid, league, day))
    game = row.pop('_game', None)
    if game and technical:
        from app.api.v9_detail import DETAIL
        extra, _ = DETAIL.view([[(game, 0)]])
        data = extra.get(game.event, {})
        for field in ('corners', 'yellow', 'red', 'half_corners', 'half_yellow', 'half_red'):
            if field in data:
                row[field] = data[field]
    return row


def _result(uid,league,day):
    """Only for local simulations, never promote a provider result into the signed ledger."""
    global _budget_day,_used
    now = datetime.now(IST)
    token = get_settings().bzzoiro_api_key
    if not token or league not in (*NAMES,*EXTRA) or not now.date()-timedelta(days=14)<=day<=now.date():
        return {}
    with _lock:
        today = now.astimezone(timezone.utc).date()
        if today!=_budget_day:
            _budget_day,_used=today,0
            _cache.clear()
        key=league,day
        until,rows=_cache.get(key,(0,{}))
        if until>monotonic():
            return rows.get(uid,{})
        if _used>=LIMIT:
            return {}
        _used+=1
        _cache[key]=monotonic()+600,{}
        native,season=EXTRA[league] if league in EXTRA else scope(league,SEASON)
        try:
            with httpx.stream('GET',BASE+'events/',headers={'Authorization':'Token '+token.get_secret_value()},
                              params=dict(league_id=native,season_id=season,date_from=str(day-timedelta(days=1)),
                                          date_to=str(day),limit=200),timeout=5,follow_redirects=False) as r:
                if r.status_code in (401,402,403,429):
                    _used=LIMIT
                    return {}
                r.raise_for_status()
                try:
                    if quota(r.headers)<=MIN_REMAINING:
                        _used=LIMIT
                        return {}
                except ValueError:
                    _used=LIMIT
                    return {}
                raw=bytearray()
                for block in r.iter_bytes():
                    raw.extend(block)
                    if len(raw)>3_000_000:
                        return {}
            import json
            rows=final_rows(json.loads(raw),league,day,now)
            _cache[key]=monotonic()+1800,rows
            return rows.get(uid,{})
        except Exception:
            return {}
