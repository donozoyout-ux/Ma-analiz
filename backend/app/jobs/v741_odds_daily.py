"""Explicit local odds tick. Shares worker.lock and quota.json with the existing worker.
Dry-run by default. No scheduler registration, SQL, remote writer or R2 credentials.
"""
import argparse
from datetime import timedelta, timezone
from getpass import getpass
from pathlib import Path
import json
import os

import httpx

from app.jobs.v6610_daily import read_file, checkpoint, exclusive, Quota, clock
from app.jobs.v74_consensus_pilot import BASE, quota as provider_quota, match_identity, instant, require, MAX_BYTES
from app.storage import v741_odds as archive
from app.storage import v742_odds_summary as summary
from app.storage.r2_daily import canonical

MAX_DAILY_REQUESTS = 800
SHARED_CEILING = 6000
MAX_PER_TICK = 20
HORIZON = timedelta(hours=48)
UPCOMING = {"NOT_STARTED","SCHEDULED","UPCOMING","TIMED","NS"}


def interval(kickoff,now):
    remaining=kickoff-now
    if remaining<=timedelta(0) or remaining>HORIZON:
        return None
    if remaining>timedelta(hours=24):
        return timedelta(hours=6)
    if remaining>timedelta(hours=6):
        return timedelta(hours=2)
    if remaining>timedelta(hours=1):
        return timedelta(minutes=30)
    return timedelta(minutes=10)


def due(state,journal,now):
    candidates=[]
    seen=set()
    for day,rows in state["days"].items():
        for fixture in rows:
            if (fixture.get("source")!="bzzoiro" or fixture.get("league_id") not in archive.LEAGUES
                    or fixture.get("status") not in UPCOMING or fixture.get("schedule_conflict")
                    or fixture.get("score") is not None):
                continue
            i=archive.identity(fixture)
            require(i["day"]==day and i["match_id"] not in seen,"FIXTURE_CONFLICT")
            seen.add(i["match_id"])
            kick=instant(i["kickoff"])
            cadence=interval(kick,now)
            if cadence is None:
                continue
            source=instant(fixture["source_observed_at"])
            if not timedelta(0)<=now-source<=timedelta(hours=24):
                continue
            prior=journal.get(i["match_id"])
            if prior:
                # Rescheduled or changed fixtures are held for manual review.
                if prior["identity"]!=i or len(prior["rows"])>=archive.MAX_ROWS:
                    continue
                if now-instant(prior["last_attempt"])<cadence:
                    continue
            candidates.append(i)
    return sorted(candidates,key=lambda i:(i["kickoff"],i["match_id"]))


def load(root,now):
    state=read_file(root/"state.json")
    folder=root/"odds-v741"
    journal=read_file(folder/"journal.json") if (folder/"journal.json").exists() else {}
    # Keep prior immutable outbox revisions; don't erase local journal records.
    require(isinstance(journal,dict) and len(journal)<=10000,"JOURNAL_LIMIT")
    for mid,p in journal.items():
        require(mid==p["identity"]["match_id"],"JOURNAL_SCOPE")
        archive.validate_identity(p["identity"])
        require(instant(p["last_attempt"])<=now,"CLOCK_REGRESSION")
        if p["rows"]:
            archive.validate_rows(p["identity"],p["rows"],now)
    return state,folder,journal


def stage_pending(folder,journal,now):
    """Recover a checkpointed observation even if a prior staging step crashed."""
    index_path=folder/"latest-pins.json"
    index=read_file(index_path) if index_path.exists() else {}
    require(isinstance(index,dict),"LOCAL_INDEX")
    days={}
    today=now.astimezone(archive.IST).date()
    for p in journal.values():
        i=p["identity"]
        day=archive.date.fromisoformat(i["day"])
        if p["rows"] and -2<=(today-day).days<=2:
            days.setdefault(i["day"],[]).append((i,p["rows"]))
    changed={}
    for day,items in sorted(days.items()):
        items.sort(key=lambda x:x[0]["match_id"])
        fingerprint=archive.digest(canonical(items))
        previous=index.get(day)
        if previous and previous.get("journal_sha256")==fingerprint:
            continue
        pin,_=archive.stage_day(folder/"outbox",day,items,now)
        sp=summary.stage(folder/"outbox",day,pin,items,now)
        index[day]=dict(history_pin=pin,summary_pin=sp,journal_sha256=fingerprint)
        changed[day]=index[day]
    if changed:
        checkpoint(index_path,index)
    return changed


def tick(root,*,execute=False,token=None,confirmed_remaining=None,limit=SHARED_CEILING,
         now_fn=clock,client_factory=httpx.Client,max_events=MAX_PER_TICK,automatic=False):
    require(type(max_events) is int and 1<=max_events<=MAX_PER_TICK,"EVENT_LIMIT")
    require((root/"state.json").is_file(),"WORKER_STATE_REQUIRED")
    require(not execute or ((automatic or (type(confirmed_remaining) is int and 1502<=confirmed_remaining<=7500))
                            and isinstance(token,str) and token and not any(c.isspace() for c in token)),
            "FREE_ACCOUNT_CONFIRMATION")
    # Same file lock as v6610_daily.tick and v671 stage: no separate counter or concurrent worker.
    with exclusive(root):
        now=now_fn()
        state,folder,journal=load(root,now)
        candidates=due(state,journal,now)
        shared=Quota(root,min(limit,SHARED_CEILING),now=now_fn)
        q=shared.status()
        utc_day=now.astimezone(timezone.utc).date().isoformat()
        budget_path=folder/(utc_day+"-quota.json")
        budget=read_file(budget_path) if budget_path.exists() else {"day":utc_day,"requests":0}
        require(budget["day"]==utc_day and type(budget["requests"]) is int
                and 0<=budget["requests"]<=MAX_DAILY_REQUESTS,"ODDS_QUOTA")
        receipt_path=folder/(utc_day+"-provider.json")
        receipt=read_file(receipt_path) if receipt_path.exists() else None
        if receipt:
            require(receipt["day"]==utc_day and type(receipt["blocked"]) is bool and type(receipt["remaining"]) is int
                    and 0<=receipt["remaining"]<=7500 and type(receipt["shared_requests"]) is int
                    and 0<=receipt["shared_requests"]<=q["requests"],"PROVIDER_RECEIPT")
        # Subtract all shared-worker attempts since the provider receipt, conservatively.
        known_remaining=max(0,receipt["remaining"]-(q["requests"]-receipt["shared_requests"])) if receipt else None
        capacity=0 if q["blocked"] or (receipt and (receipt["blocked"] or known_remaining<1502)) else max(0,min(MAX_DAILY_REQUESTS-budget["requests"],
                 shared.limit-q["requests"]))//2
        selected=candidates[:min(max_events,capacity)]
        result=dict(status="DRY_RUN",due=len(candidates),selected=len(selected),requests=0,
                    archived=0,shared=q,production_writes=0,day_pins={},summary_pins={})
        if not execute:
            return result
        if not selected:
            pending=stage_pending(folder,journal,now)
            result.update(status="LOCAL_NOOP",day_pins={d:v["history_pin"] for d,v in pending.items()},
                          summary_pins={d:v["summary_pin"] for d,v in pending.items()})
            return result
        folder.mkdir(parents=True,exist_ok=True)
        remaining=known_remaining if automatic else min(confirmed_remaining,known_remaining) if known_remaining is not None else confirmed_remaining
        # Only the first GET of an automatic UTC day may probe an unknown account balance.
        # Its response must establish the free policy before any further call.
        probe_available=automatic and receipt is None
        def save_receipt(value,blocked):
            checkpoint(receipt_path,dict(day=utc_day,remaining=value,blocked=blocked,shared_requests=shared.status()["requests"]))
        def fetch(client,i,suffix):
            nonlocal remaining,probe_available
            require(now_fn().astimezone(timezone.utc).date().isoformat()==utc_day,"UTC_DAY_CHANGED")
            require(now_fn()<instant(i["kickoff"]) and (probe_available or (remaining is not None and remaining>=1501)),"PREMATCH_OR_RESERVE")
            require(budget["requests"]<MAX_DAILY_REQUESTS,"ODDS_QUOTA")
            url=BASE+str(i["event_id"])+"/"+suffix
            request=client.build_request("GET",url,headers={"Authorization":"Token "+token,
                                                            "Accept":"application/json"})
            # Count attempted HTTP before sending, including transport errors.
            shared.reserve(request)
            budget["requests"]+=1
            checkpoint(budget_path,budget)
            result["requests"]+=1
            # Fail closed across crashes, bad headers, authentication or rate-limit errors.
            # A validated response replaces this provisional stop receipt.
            probe_available=False
            save_receipt(0,True)
            response=client.send(request,stream=True)
            try:
                shared.observe(response)
                require(response.status_code==200,"PROVIDER_HTTP_"+str(response.status_code))
                remaining=provider_quota(response.headers)
                save_receipt(remaining,False)
                require(response.headers.get("content-type","").split(";")[0].strip()=="application/json","CONTENT_TYPE")
                body=bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    require(len(body)<=MAX_BYTES,"BODY_LIMIT")
            finally:
                response.close()
            return json.loads(body),archive.digest(body)
        # No automatic retries; provider error ends this tick, not the old scheduler.
        with client_factory(timeout=15,follow_redirects=False,trust_env=False) as client:
            for i in selected:
                if (not probe_available and (remaining is None or remaining<1502)) or now_fn()>=instant(i["kickoff"]):
                    break
                prior=journal.setdefault(i["match_id"],dict(identity=i,rows=[],last_attempt=now.isoformat()))
                prior["last_attempt"]=now_fn().isoformat()
                checkpoint(folder/"journal.json",journal)
                try:
                    event,eh=fetch(client,i,"")
                    match_identity(event,dict(id=i["event_id"],league_id=archive.LEAGUES[i["league"]],
                        home_team_id=i["home_id"],away_team_id=i["away_id"],event_date=i["kickoff"]),now_fn())
                    payload,oh=fetch(client,i,"odds/")
                    row=archive.observation(i,payload,now_fn(),eh,oh)
                    rows=prior["rows"]+[row]
                    archive.validate_rows(i,rows,now_fn())
                    prior["rows"]=rows
                    checkpoint(folder/"journal.json",journal)
                    result["archived"]+=1
                except (ValueError,TypeError,KeyError,RuntimeError,httpx.HTTPError) as exc:
                    msg=str(exc)
                    result["stop"]=msg if msg.isascii() and msg.replace("_","").isalnum() and len(msg)<80 else type(exc).__name__
                    break
        pending=stage_pending(folder,journal,now_fn())
        result["day_pins"]={d:v["history_pin"] for d,v in pending.items()}
        result["summary_pins"]={d:v["summary_pin"] for d,v in pending.items()}
        result.update(status="STOPPED" if result.get("stop") else "LOCAL_OK",shared=shared.status(),
                      provider_remaining=remaining)
        return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--worker-root",type=Path,required=True)
    modes=p.add_mutually_exclusive_group()
    modes.add_argument("--collect-local",action="store_true")
    modes.add_argument("--automatic-local",action="store_true")
    p.add_argument("--max-events",type=int,default=MAX_PER_TICK)
    a=p.parse_args()
    try:
        require(os.name=="nt" and os.getenv("RENDER")!="true","LOCAL_WINDOWS_ONLY")
        # The same root used by the running Windows worker; no separate budget copy.
        expected=Path(os.environ["LOCALAPPDATA"])/"MacAnaliz"/"v671"
        require(a.worker_root.resolve()==expected.resolve(),"SHARED_WORKER_ROOT_REQUIRED")
        token=None
        remaining=None
        if a.collect_local:
            require(input("Confirm existing FREE account, no parallel backfill; type LOCAL ODDS TICK: ").strip()=="LOCAL ODDS TICK","NOT_APPROVED")
            value=input("Current free-account remaining football requests (digits or comma grouping): ").strip()
            import re
            require(bool(re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)",value)),"ENTER_NUMERIC_QUOTA_NOT_TOKEN")
            remaining=int(value.replace(",",""))
            token=getpass("Existing Bzzoiro token: ").strip()
        if a.automatic_local:
            require(os.getenv("MA_ANALIZ_V742_AUTOMATIC_LOCAL")=="1","AUTOMATION_NOT_ENABLED")
            token=os.environ.pop("MA_ANALIZ_V742_LOCAL_TOKEN","").strip()
        result=tick(a.worker_root,execute=a.collect_local or a.automatic_local,token=token,confirmed_remaining=remaining,max_events=a.max_events,automatic=a.automatic_local)
        print(json.dumps(result,ensure_ascii=False))
        return 1 if result["status"]=="STOPPED" else 0
    except Exception as exc:
        print("STOP",type(exc).__name__)
        return 1


if __name__=="__main__":
    raise SystemExit(main())
