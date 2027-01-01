"""Public V0 display contract. Keep bulk and diagnostic routes off the web service."""
from datetime import date, datetime, timedelta
import json
from os import getenv
import re
from zoneinfo import ZoneInfo

from fastapi.responses import JSONResponse

IST = ZoneInfo("Europe/Istanbul")
ROOT = "/api/v1/"
MATCH = re.compile(r"local-archive/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})")
STATIC = {"v107/tracking", "home-calendar", "v751/history-coverage", "health", "local-archive", "v6/daily/backtest", "v66/worker/status"}
H2H = {"match_id", "league", "home_team", "away_team", "as_of", "window", "venue",
       "competition", "season", "date_from", "date_to"}


def enabled():
    return (getenv("RENDER") == "true" or getenv("MA_ANALIZ_R2_READ_ONLY") == "1"
            or getenv("MA_ANALIZ_PRELOAD_R2") == "1"
            or (getenv("MA_ANALIZ_STORAGE_MODE") == "r2_only" and getenv("MA_ANALIZ_V6610") == "1"))


def in_week(value):
    today = datetime.now(IST).date()
    try:
        day = date.fromisoformat(value)
    except (ValueError, TypeError):
        return False
    return value == day.isoformat() and today <= day <= today + timedelta(days=6)


def allowed(path, params):
    if len(params.multi_items()) != len(params) or any(len(v)>128 for v in params.values()):
        return False
    if path == "coupon-models":
        today = datetime.now(IST).date()
        return set(params)=={"day"} and params["day"] in (str(today),str(today+timedelta(days=1)))
    if path.endswith('/coupon-final') and MATCH.fullmatch(path[:-13]):
        from app.api.cup_fixture_display import NAMES
        today = datetime.now(IST).date()
        return ((set(params)=={'day','league'} or
                 (set(params)=={'day','league','technical'} and params['technical']=='1'))
                and params['league'] in (*NAMES,'nl.1','en.2')
                and params['day'] in {str(today-timedelta(days=i)) for i in range(15)})
    if path in STATIC:
        return not params
    if path == "fixtures/daily":
        if set(params)=={"day","odds"}:
            return params["odds"]=="true" and params["day"] in {datetime.now(IST).date().isoformat(),(datetime.now(IST).date()+timedelta(days=1)).isoformat()}
        return set(params) == {"day"} and in_week(params["day"])
    if path == "v6/daily/predictions":
        return dict(params) == {"recent":"true"}
    if path == "v6/daily/performance":
        return set(params) == {"days"} and params["days"] in ("7","30","90")
    if path == "h2h":
        return (set(params) <= H2H and bool(MATCH.fullmatch("local-archive/"+params.get("match_id","")))
                and {"home_team","away_team","league","as_of"} <= set(params))
    if path.endswith('/insights') and MATCH.fullmatch(path[:-9]):
        return (set(params) <= {'day','size','venue','competition'}
                and ('day' not in params or in_week(params['day']))
                and params.get('size','10') in ('5','10','20')
                and params.get('venue','all') in ('all','home','away')
                and params.get('competition','all') in ('all','same'))
    if MATCH.fullmatch(path):
        return not params or (set(params) == {"day"} and in_week(params["day"]))
    return False


def pick(row, fields):
    return {key:row[key] for key in fields.split() if key in row}


def display(path, body, *, calendar_ids=frozenset()):
    if path == "v751/history-coverage":
        result = pick(body, "status base_matches additional_score_matches total_matches full_technical_matches training publishable")
        if body.get("status") == "MANIFEST_VERIFIED":
            result["league_seasons"] = [pick(row, "league season matches source") for row in body.get("league_seasons", [])]
        return result
    if path == "local-archive":
        return dict(manifest=body["manifest"], total=body["total"],
                    items=[pick(r, "id date league kickoff_utc home_team away_team regulation")
                           for r in body["items"][:60]],
                    partitions=[pick(p, "league season updated counts blocked") for p in body["partitions"]])
    if path == "fixtures/daily":
        result=dict(matches=[pick(r, "id date league_id league_name status kickoff_time kickoff_utc "
                                  "home_team away_team score regulation source_observed_at schedule_conflict live_score_status live_score_observed_at display_only minute ht live_stats calendar_fixture calendar_model recent_form")
                             for r in body["matches"]])
        from app.api.cup_fixture_display import approved
        from app.api.season_display import logo
        for raw, safe in zip(body["matches"], result["matches"]):
            if not raw.get("schedule_conflict") and (approved(raw) or raw.get("id") in calendar_ids):
                for side in ("home", "away"):
                    url = logo(raw.get(side + "_provider_team_id"))
                    if url:
                        safe[side + "_logo_url"] = url
        # A daily snapshot is not a certified complete calendar. V110 (account-holder
        # request 2027-01-01) extends the coverage labels to every European first
        # division in the Bzzoiro catalog plus the added second tiers.
        leagues = ("de.bl1","en.pl","es.1","it.1","fr.1","be.1","tr.1","en.2","nl.1","uefa.cl","uefa.el","uefa.ecl",
                   "at.1","cz.1","dk.1","fi.1","pl.1","ro.1","sk.1","se.1","ch.1","no.1","bg.1",
                   "it.2","fr.2","nl.2","pt.2","es.2","tr.2","sco.2")
        blocked = {r.get("league_id") for r in body.get("blocked_leagues", [])}
        failed = {r.get("league_id", "all") for r in body.get("failures", [])}
        result["league_coverage"] = []
        for league in leagues:
            rows = [r for r in result["matches"] if r.get("league_id") == league]
            count = sum(not r.get("schedule_conflict") for r in rows)
            conflict = any(r.get("schedule_conflict") for r in rows)
            status = ("SOURCE_BLOCKED" if league in blocked and not count else
                      "PARTIAL" if count and (conflict or league in failed or "all" in failed) else
                      "SOURCE_UNAVAILABLE" if league in failed or "all" in failed else
                      "SCHEDULE_CONFLICT" if conflict else
                      "FIXTURES_AVAILABLE" if count else "UNCONFIRMED")
            result["league_coverage"].append(dict(league_id=league, status=status,
                                                  matches=count, calendar_complete=False))
        if "odds_status" in body:
            from app.jobs.v74_consensus_pilot import FIELDS
            result["odds_status"]=body["odds_status"]
            if body.get("odds_refresh") in ("IDLE", "LOADING", "PAUSED", "DISABLED"):
                result["odds_refresh"] = body["odds_refresh"]
            for r,safe in zip(body["matches"],result["matches"]):
                s=r.get("odds_summary")
                if s:
                    safe["odds_summary"]=pick(s,"observations distinct_polls")
                    for key in ("first","latest"):
                        safe["odds_summary"][key]=pick(s[key],"observed_at provider_last_polled_at")
                        safe["odds_summary"][key]["odds"]={k:s[key]["odds"].get(k) for k in FIELDS}
        return result
    if path == "h2h":
        result = pick(body, "windows total_h2h as_of note")
        for side in ("team_a", "team_b"):
            result[side] = pick(body[side], "name")
        result["matches"] = [pick(r, "date kickoff_utc home_team away_team home_score away_score "
                                      "venue competition season referee") for r in body["matches"]]
        return result
    if path.endswith('/insights') and MATCH.fullmatch(path[:-9]):
        return pick(body, 'id state base extra day teams power sample eligible similar simulation '
                          'season_model meetings nearest_outcomes benchmark metrics technical cutoff latest training publishable')
    if MATCH.fullmatch(path):
        result = pick(body, "id day manifest source analysis_kind teams technical")
        history = body.get("odds_history")
        if history:
            result["odds_history"] = pick(history, "status source kickoff")
            result["odds_history"]["observations"] = [pick(r, "observed_at provider_last_polled_at odds") for r in history.get("observations", [])[:256]]
        analysis = body.get("analysis")
        result["analysis"] = pick(analysis, "cards created_at elo notes model_version model_sha256 "
                                  "technical_manifest original_manifest publishable") if analysis else None
        return result
    if path == "v6/daily/performance":
        return pick(body, "models days status publishable analysis_markets primary")
    if path == "v66/worker/status":
        return pick(body, "release_time release_count daily_rows scheduler_active quota error running last_check next_run quota_limit history "
                          "storage_mode production_r2_write publishable")
    return body


async def serve(request, call_next):
    path = request.scope["path"]
    if request.method not in {"GET","HEAD","OPTIONS"}:
        return JSONResponse({"detail":"READ_ONLY_BETA"}, status_code=405)
    if path in ("/health/live", "/health"):
        return await call_next(request)
    if not path.startswith(ROOT) or len(request.scope["query_string"]) > 2048:
        return JSONResponse({"detail":"NOT_FOUND"}, status_code=404)
    route = path[len(ROOT):]
    if not allowed(route, request.query_params):
        return JSONResponse({"detail":"DISPLAY_SCOPE_ONLY"}, status_code=403)
    if route == "v107/tracking":
        from starlette.concurrency import run_in_threadpool
        from app.api.v107_tracking import current
        return JSONResponse(await run_in_threadpool(current),headers={"Cache-Control":"private, no-store"})
    if route == "home-calendar":
        from starlette.concurrency import run_in_threadpool
        from app.api.home_calendar import calendar
        return JSONResponse(await run_in_threadpool(calendar), headers={"Cache-Control":"private, no-store"})
    if route=="coupon-models" or route.endswith("/coupon-final"):
        from starlette.concurrency import run_in_threadpool
        from app.api.coupon_models import models,result
        day=date.fromisoformat(request.query_params['day'])
        if route=='coupon-models':
            data=await run_in_threadpool(models,day)
        else:
            data=await run_in_threadpool(result,route.split('/')[1],request.query_params['league'],day,
                                           request.query_params.get('technical') == '1')
        return JSONResponse(data,headers={"Cache-Control":"private, no-store"})
    if (route.startswith("local-archive/") and request.query_params.get("day")
            and (route.endswith("/insights") or MATCH.fullmatch(route))):
        from app.api.season_display import lookup, detail
        from starlette.concurrency import run_in_threadpool
        mid = route.split("/")[1]
        found = lookup(mid, request.query_params["day"])
        if found:
            data = await run_in_threadpool(detail,mid,*found,request.query_params,route.endswith("/insights"))
            return JSONResponse(display(route,data),headers={"Cache-Control":"private, no-store"})
    if route.endswith("/insights"):
        from starlette.concurrency import run_in_threadpool
        from app.api.v9_detail import match_insights
        from fastapi import HTTPException
        params = request.query_params
        try:
            data = await run_in_threadpool(match_insights, route.split('/')[1],
                date.fromisoformat(params["day"]) if "day" in params else None,
                int(params.get("size",10)),params.get("venue","all"),params.get("competition","all"))
        except HTTPException as exc:
            return JSONResponse({"detail":"MATCH_UNAVAILABLE"},status_code=exc.status_code)
        return JSONResponse(display(route,data),headers={"Cache-Control":"private, no-store"})
    response = await call_next(request)
    if response.status_code != 200 or request.method != "GET":
        return response
    raw = bytearray()
    async for chunk in response.body_iterator:
        raw.extend(chunk)
        if len(raw) > 4_000_000:
            return JSONResponse({"detail":"DISPLAY_LIMIT"}, status_code=503)
    body = json.loads(raw)
    calendar_ids = set()
    if route=="fixtures/daily":
        from app.api.season_display import additional
        from starlette.concurrency import run_in_threadpool
        day = request.query_params["day"]
        extra = await run_in_threadpool(additional,day,body["matches"])
        if extra and request.query_params.get("odds")=="true":
            from app.api.prematch_odds import supplement, utcnow
            quotes, state = supplement(date.fromisoformat(day),extra,utcnow(),{})
            for row in extra:
                if row["id"] in quotes:
                    row["odds_summary"] = quotes[row["id"]]
            if state=="LOADING":
                body["odds_refresh"]=state
        if extra:
            from app.api.v781_live_scores import refresh
            extra = (await run_in_threadpool(refresh, {"matches": extra},
                                            date.fromisoformat(day), datetime.now(IST)))["matches"]
            calendar_ids = {row["id"] for row in extra}
        body["matches"].extend(extra)
        body["matches"].sort(key=lambda r:r.get("kickoff_time") or r.get("kickoff_utc") or "Z")
    return JSONResponse(display(route,body,calendar_ids=calendar_ids),headers={"Cache-Control":"private, no-store"})
