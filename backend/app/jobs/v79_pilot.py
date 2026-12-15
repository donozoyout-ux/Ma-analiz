"""Explicit read-only provider pilot against the signed state. No scheduler hooks."""
from copy import deepcopy
from datetime import date, timedelta
import os

import httpx
from dotenv import dotenv_values
from app.core.config import ENV_FILE, get_settings
from app.jobs import v6610_daily as worker
from app.jobs.v667_transfer import profile
from app.jobs.v666_daily import LEAGUES, TECH, halftime
from app.jobs.v79_result_rehearsal import rehearse, check
from app.jobs.v79_settlement_audit import audit
from app.providers.bzzoiro import BzzoiroProvider
from app.providers.openligadb import OpenLigaDBProvider
from app.storage.r2_daily import instant


def configure(public):
    if os.getenv("RENDER") or not ENV_FILE.is_file():
        raise ValueError("LOCAL_ENV_REQUIRED")
    os.environ.update(profile(ENV_FILE))
    os.environ.update(MA_ANALIZ_R2_READ_ONLY="1",MA_ANALIZ_STORAGE_MODE="r2_only",
                      MA_ANALIZ_V6610="1",MA_ANALIZ_INDEX_PUBLIC_KEY=public,
                      BZZOIRO_API_KEY=dotenv_values(ENV_FILE)["BZZOIRO_API_KEY"])
    get_settings.cache_clear()


class Events:
    """Re-use the scoped list response instead of making a second GET per match."""
    def __init__(self, events):
        self.events=events

    def get_event(self, mid):
        return self.events[mid]


def apply(state, local, events, secondary, counter):
    now=worker.clock()
    # Technical observations come from the existing identity-bound local journal.
    report=rehearse(state,Events(events),now,counter,limit=50,include_technical=False)
    work=deepcopy(state)
    rows={r["id"]:r for group in work["days"].values() for r in group}
    cache={r["id"]:r for group in local["days"].values() for r in group}
    ledger=worker.InMemoryObjectStore()
    for saved in work["predictions"].values():
        worker.write(ledger,"prediction",saved["payload"])
    for obs in report["observations"]:
        mid=obs["match_id"]
        row=rows[mid]
        raw=events[row["source_match_id"]]
        p=work["predictions"][mid]
        check(row,p["payload"],raw,now)
        row.update(status="FINISHED",provider_status=raw["status"],score=obs["score"],
                   source_observed_at=obs["observed_at"],half_time=halftime(raw))
        old=cache.get(mid)
        if old and old["status"]=="FINISHED":
            if (local["predictions"].get(mid)!=p or any(old.get(k)!=row.get(k) for k in
                    ("source_match_id","home_provider_team_id","away_provider_team_id",
                     "league_id","kickoff_time","score","season"))):
                raise ValueError("STALE_CACHE")
            if old.get("technical_observed_at") and instant(row["kickoff_time"])<instant(old["technical_observed_at"])<=now:
                for key in (*TECH,"referee","referee_id","technical_observed_at"):
                    if old.get(key) is not None:
                        if row.get(key) is not None and row[key]!=old[key]:
                            raise ValueError("TECH_CONFLICT")
                        row[key]=old[key]
        found=worker.corroborate(ledger,row,secondary.get(row["league_id"],[]),worker.clock())
        if found:
            work["settlements"][mid],work.setdefault("outcomes",{})[mid]=found
    if work["predictions"]!=state["predictions"]:
        raise ValueError("FROZEN")
    return work,report


def pilot(root,out,state,version):
    if not version or len(state["predictions"])!=35:
        raise ValueError("PILOT_SCOPE")
    if (out/"observations.json").exists() or out.resolve()==root.resolve():
        raise ValueError("PILOT_ALREADY_RUN_OR_UNSAFE_DIRECTORY")
    out.mkdir(parents=True,exist_ok=True)
    budget=out/"budget.json"
    with worker.exclusive(root):
        quota=worker.Quota(root,min(6000,get_settings().bzzoiro_daily_request_limit))
        local=worker.read_file(root/"state.json")
        count=worker.read_file(budget) if budget.exists() else {"requests":0}
        def guard(req):
            if (req.method!="GET" or req.url.scheme!="https" or
                req.url.host not in ("sports.bzzoiro.com","api.openligadb.de")
                or count["requests"]>=50 or count.get("blocked")):
                raise RuntimeError("PILOT_STOP")
            count["requests"]+=1
            worker.checkpoint(budget,count)
            quota.reserve(req)
        def observe(resp):
            quota.observe(resp)
            if resp.status_code==429:
                count["blocked"]=True
                worker.checkpoint(budget,count)
                raise RuntimeError("RATE_LIMIT")
        start=min(date.fromisoformat(p["payload"]["day"]) for p in state["predictions"].values())
        end=max(date.fromisoformat(p["payload"]["day"]) for p in state["predictions"].values())
        if (end-start).days>7:
            raise ValueError("WINDOW")
        events={}
        with httpx.Client(timeout=15,event_hooks={"request":[guard],"response":[observe]}) as client:
            provider=BzzoiroProvider(base_url="https://sports.bzzoiro.com/api/v2/",client=client,cache_enabled=False)
            for league in sorted({p["payload"]["league"] for p in state["predictions"].values()}):
                if league not in {"en.pl","de.bl1","fr.1","it.1","es.1","be.1"}:
                    raise ValueError("LEAGUE")
                page=provider.list_events(league_id=LEAGUES[league],date_from=start-timedelta(days=1),date_to=end,limit=200)
                if page["next"] or len(page["results"])!=page["count"]:
                    raise ValueError("INCOMPLETE")
                for raw in page["results"]:
                    mid=str(raw["id"])
                    if mid in events:
                        raise ValueError("DUPLICATE")
                    events[mid]=raw
            second=OpenLigaDBProvider(client=client,max_retries=1,requests_per_minute=30)
            secondary={lg:second.get_competition_window(code,start,end)
                       for lg,code in (("de.bl1","bl1"),("en.pl","pl"))}
        work,report=apply(state,local,events,secondary,count)
        work["last_quota"]=quota.status()
        worker.checkpoint(out/"state.json",work)
        worker.checkpoint(out/"observations.json",report)
        return dict(version=version,requests=count["requests"],records=report["result_counts"],
                    settlements=len(work["settlements"]),audit=audit(work,worker.clock()))
