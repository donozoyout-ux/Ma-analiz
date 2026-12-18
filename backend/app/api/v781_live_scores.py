"""Display-only live observations for existing, approved Bzzoiro fixtures.

Never changes signed daily packages, archive, settlement or prediction state.
Process-local bounded cache/budget; use only on a single web process.
"""
from datetime import datetime, timedelta, timezone
from os import getenv
from threading import Lock
from time import monotonic
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

from app.archive.versioned_archive import scope
from app.core.config import get_settings
from app.providers.bzzoiro import BzzoiroProvider
from app.providers.base import ProviderRateLimited

IST = ZoneInfo("Europe/Istanbul")
BASE = "https://sports.bzzoiro.com/api/v2/"
TTL = 180
RETRY = 60
BUDGET = 600
MAX_PER_CALL = 4
TERMINAL = {"FINISHED", "FINAL", "FT", "CANCELLED", "CANCELED", "POSTPONED", "REPLACED"}
LIVE = {"LIVE", "IN_PLAY", "IN_PROGRESS", "1ST_HALF", "2ND_HALF", "HT", "HALFTIME",
        "EXTRA_TIME", "PENALTIES"}
STATUSES = LIVE | TERMINAL | {"NOTSTARTED", "NOT_STARTED", "SCHEDULED"}
_LOCK = Lock()
_cache = {}
_budget_day = None
_used = 0
_blocked = False


def instant(value):
    dt = datetime.fromisoformat(str(value).replace("Z","+00:00"))
    if dt.tzinfo is None:
        raise ValueError("TIMEZONE_REQUIRED")
    return dt


def identity(row, day, now):
    if (row.get("source","").casefold() != "bzzoiro" or row.get("schedule_conflict")
            or row.get("status","").upper() in TERMINAL or row.get("date") != day.isoformat()):
        return None
    mid = str(row["source_match_id"])
    if not mid.isdecimal() or int(mid)<=0 or row["id"] != str(uuid5(NAMESPACE_URL,f"ma-analiz/bzzoiro/match/{mid}")):
        return None
    if row.get("calendar_fixture"):
        # Only display fixtures verified against the current season calendar.
        from app.api.season_display import odds_key, SEASON
        key = odds_key(row)
        if (not key or row["season"] != SEASON or str(key[0]) != mid
                or key[2:4] != (row.get("home_provider_team_id"), row.get("away_provider_team_id"))):
            return None
        native, season = key[4:]
    else:
        native, season = scope(row["league_id"],row["season"])
    if str(row["provider_season_id"]) != season:
        return None
    kickoff = instant(row["kickoff_time"])
    if kickoff.astimezone(IST).date()!=day or kickoff>now or now-kickoff>timedelta(hours=8):
        return None
    teams = tuple(row.get(s+"_provider_team_id") for s in ("home","away"))
    if any(type(x) is not int or x<=0 for x in teams) or teams[0]==teams[1]:
        return None
    return mid,native,season,kickoff,teams


def observation(row, raw, ident, now):
    mid,native,season,kickoff,teams=ident
    if (str(raw["id"])!=mid or str(raw["league_id"])!=native or str(raw["season_id"])!=season
            or instant(raw["event_date"])!=kickoff
            or tuple(raw[s+"_team_id"] for s in ("home","away"))!=teams):
        raise ValueError("LIVE_IDENTITY_CONFLICT")
    status=str(raw["status"]).upper()
    if status not in STATUSES:
        raise ValueError("LIVE_STATUS_UNKNOWN")
    if status in {"NOTSTARTED","NOT_STARTED","SCHEDULED"}:
        return dict(status="NOT_STARTED", score=None, live_score_observed_at=now.isoformat())
    score=[raw.get("home_score"),raw.get("away_score")]
    if not all(type(x) is int and 0<=x<=100 for x in score) or status not in LIVE|{"FINISHED","FINAL","FT"}:
        score=None
    result = dict(status=status,score=score,live_score_observed_at=now.isoformat())
    minute = raw.get('current_minute')
    if type(minute) is int and 0<=minute<=150 and status in LIVE:
        result['minute'] = minute
    ht = [raw.get('home_score_ht'),raw.get('away_score_ht')]
    if score and status not in ('1ST_HALF',) and all(type(v) is int and 0<=v<=s for v,s in zip(ht,score)):
        result['ht'] = ht
    return result


def refresh(report, day, now, *, provider_factory=BzzoiroProvider):
    global _budget_day,_used,_blocked
    if getenv("MA_ANALIZ_LIVE_SCORE_DISPLAY")!="1" or day!=now.astimezone(IST).date():
        return report
    rows=[dict(r) for r in report["matches"]]
    candidates=[]
    for row in rows:
        try:
            ident=identity(row,day,now)
        except (ValueError,KeyError,TypeError,AttributeError):
            continue
        if ident is not None:
            candidates.append((row,ident))
    if not candidates:
        return report
    if not _LOCK.acquire(blocking=False):
        for row, _ in candidates:
            row["live_score_status"]="UNAVAILABLE"
        return {**report,"matches":rows}
    try:
        utc_day=now.astimezone(timezone.utc).date()
        if _budget_day!=utc_day:
            _budget_day,_used,_blocked=utc_day,0,False
            _cache.clear()
        todo=[]
        for row,ident in candidates:
            key=(day,row["id"],ident)
            saved=_cache.get(key)
            if not saved or monotonic()-saved[0]>= (TTL if saved[2] else RETRY):
                todo.append((row,ident,key,saved))
        todo.sort(key=lambda item:item[3][0] if item[3] else -1)
        settings=get_settings()
        if todo and not _blocked and _used<BUDGET and settings.bzzoiro_api_key:
            provider=None
            try:
                provider=provider_factory(base_url=BASE,timeout_seconds=2,requests_per_minute=60,
                                          daily_request_limit=BUDGET,cache_enabled=False)
                for row,ident,key,saved in todo[:min(MAX_PER_CALL,BUDGET-_used)]:
                    _used+=1
                    try:
                        raw=provider.get_event(ident[0])
                        result=observation(row,raw,ident,datetime.now(timezone.utc))
                        if result['status'] in LIVE and _used + len(todo) < BUDGET:
                            from app.api.v9_detail import stats
                            _used += 1
                            try:
                                result['live_stats'] = stats(provider.get_event_statistics(ident[0]),ident[0])
                            except ProviderRateLimited:
                                _blocked = True
                            except Exception:
                                pass
                        _cache[key]=(monotonic(),result,True)
                        if _blocked:
                            break
                    except ProviderRateLimited:
                        _blocked=True
                        break
                    except Exception:
                        _cache[key]=(monotonic(),saved[1] if saved else None,False)
            except Exception:
                pass
            finally:
                if provider is not None:
                    provider.close()
        for row,ident in candidates:
            saved=_cache.get((day,row["id"],ident))
            if not saved or not saved[1]:
                row["live_score_status"]="UNAVAILABLE"
                continue
            # Never modify the underlying archive row or its source observation timestamp.
            row.update(saved[1])
            row["live_score_status"]="OBSERVED" if saved[2] and monotonic()-saved[0]<TTL else "STALE"
        return {**report,"matches":rows}
    finally:
        _LOCK.release()
