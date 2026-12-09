"""V5.18 read-only evidence recovery and bounded local technical collection."""
import argparse
from collections import defaultdict,Counter
from datetime import datetime,date,timezone,timedelta
import json
from pathlib import Path
import re
import os

from app.jobs import v517_evidence as ev, v516_readiness as ready, v512_history as prev, v514_history as txt
from app.jobs.v511_inventory import inventory,pair
from app.jobs.dynamic_team_history import write_isolated
from app.providers.bzzoiro import BzzoiroProvider
from app.providers.base import ProviderFailure

HOST="https://ma-analiz-2.onrender.com"
TECH=ev.TECH

def fetch_bulletin(output):
    import httpx
    today=datetime.now(ready.cutoff_at(date.today()).tzinfo).date()
    matches=[]; failures=[]; receipts=[]
    for endpoint in ("/api/v1/source-bulletin", "/api/v1/archive/r2/daily-fixtures?day="+today.isoformat()):
        try:
            with httpx.stream("GET",HOST+endpoint,timeout=45,follow_redirects=False) as response:
                response.raise_for_status()
                data=bytearray()
                for chunk in response.iter_bytes():
                    if len(data)+len(chunk)>2_000_000: raise ValueError("BULLETIN_SIZE")
                    data.extend(chunk)
            obj=json.loads(data)
            if not isinstance(obj.get("matches"),list): raise ValueError("BULLETIN_SCHEMA")
            receipt=prev.immutable(Path(output)/"bulletin"/(prev.sha(data)+".json"),bytes(data))
            receipts.append({"endpoint":endpoint,**receipt})
            for row in obj["matches"]:
                if row.get("status") in {"FINISHED","FINAL","FT","SOURCE_SCORE_REPORTED"}: continue
                raw=row.get("date")
                if not raw:
                    stamp=ev.aware(row.get("start_time"))
                    if stamp is None: continue
                    raw=stamp.astimezone(ready.cutoff_at(today).tzinfo).date().isoformat()
                day=date.fromisoformat(raw)
                if today<=day<=today+timedelta(days=7): matches.append({**row,"date":raw})
            failures.extend(obj.get("failures",[]))
        except (httpx.HTTPError,ValueError,KeyError,TypeError) as exc:
            failures.append({"endpoint":endpoint,"reason":type(exc).__name__})
    unique={}
    for row in matches:
        k=(row["league_id"],row["date"],row["home_team"].casefold(),row["away_team"].casefold())
        unique.setdefault(k,row)
    return {"matches":list(unique.values()),"failures":failures,"receipts":receipts,
            "day":today.isoformat(),"status":"PARTIAL" if failures else "FETCHED","promotion":"NO_GO"}

def r2_evidence(rows,store):
    # Existing verified daily snapshot reader supplies manifest-bound
    # observation times. Raw inventory is NOT proof of first availability.
    from app.analysis.archive_readback import read_analysis_archive
    from app.jobs.v511_inventory import observation
    from app.jobs.european_league_r2 import source_block,source_for
    index={ready.archive_key(r):r for r in rows}
    proofs=defaultdict(list); failures=[]
    scopes=sorted({k[:2] for k in index if k[1] in {"2024-2025","2025-2026","2026-2027"} and k[0] in {"en.pl","es.1","de.bl1","it.1","fr.1","be.1","tr.1"}})
    # Restrict to manifest-backed daily rows, not legacy timestamps.
    from app.api.european_league_r2 import read_season
    for lg,se in scopes:
        try:
            if source_block(lg,se): continue
            data=read_season(store,source_for(lg,se),with_observation=True,with_receipt=True)
            for raw in data:
                k,values,_=observation(raw,lg,se,"season-bulk")
                row=index.get(k)
                if row is None or values.get("score")!=pair([row["home_score"],row["away_score"]]): continue
                stamp=raw.get("observed_at")
                if not isinstance(stamp,datetime) or stamp.utcoffset() is None or stamp.date()<date.fromisoformat(k[2]): continue
                receipt=raw.get("archive_receipt")
                if not isinstance(receipt,dict): continue
                proofs[k].append({"observed_at":stamp.isoformat(),"provider":"openfootball",
                   "source_url":raw.get("source_url"),"values":list(values["score"]),
                   "receipt":receipt,"regulation_verified":False})
        except Exception as exc:
            failures.append({"league":lg,"season":se,"reason":type(exc).__name__})
    for k,items in proofs.items():
        row=index[k]; evidence=json.loads(row["field_evidence_json"])
        evidence["score"].extend(items)
        row["field_evidence_json"]=json.dumps(evidence,sort_keys=True)
        row["score_observed_at"]=min(ev.aware(x["observed_at"]) for x in evidence["score"]).isoformat()
    return {"score_matches":len(proofs),"failures":failures,"scopes":len(scopes),
            "note":"Only manifest-backed score evidence; technical R2 timestamps not inferred."}

class Budget:
    """Persistent UTC-day reservation; charge before network attempt.
    Single-process lock; no account-wide quota assertion."""
    def __init__(self,root,limit):
        if not 1<=limit<=500: raise ValueError("LOCAL_LIMIT")
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
        self.path=self.root/(datetime.now(timezone.utc).date().isoformat()+".json")
        self.lock=self.root/"collector.lock";self.limit=limit
    def __enter__(self):
        self.fd=os.open(self.lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY)
        return self
    def __exit__(self,*args):
        os.close(self.fd);self.lock.unlink()
    def reserve(self):
        used=json.loads(self.path.read_text())["attempts"] if self.path.exists() else 0
        if type(used) is not int or used<0 or used>=self.limit: raise ValueError("LOCAL_DAILY_BUDGET")
        temp=self.path.with_suffix(".tmp")
        temp.write_text(json.dumps({"attempts":used+1}),encoding="utf-8")
        os.replace(temp,self.path)
        return used+1

def collect(plan_path,approvals,output,limit,provider_factory=BzzoiroProvider):
    plan=txt.checked_json(plan_path)
    if plan.get("status")!="PLAN_ONLY": raise ValueError("PLAN_REQUIRED")
    tasks=plan["planned_direct_stats"]
    if len(tasks)>500: raise ValueError("TASK_LIMIT")
    # Explicit separate grant for this isolated collection, not inherited from pilot.
    grants=json.loads(Path(approvals).read_text(encoding="utf-8-sig"))
    if grants.get("scope")!="isolated_v518_technical" or grants.get("approved") is not True or not grants.get("review_reference"):
        raise ValueError("APPROVAL_REQUIRED")
    allowed=set(grants.get("leagues",[]))
    output=Path(output);results=[];seen=set()
    with Budget(output/"quota",limit) as budget:
        provider=provider_factory(base_url="https://sports.bzzoiro.com/api/v2/",cache_enabled=False,daily_request_limit=limit,requests_per_minute=30)
        try:
            for task in tasks:
                mid=str(task.get("provider_match_id") or "")
                if not re.fullmatch(r"[1-9][0-9]*",mid) or mid in seen: continue
                seen.add(mid)
                if task["key"][0] not in allowed: continue
                checkpoint=output/"checkpoints"/(mid+".json")
                if checkpoint.exists():
                    obj=json.loads(checkpoint.read_text(encoding="utf-8"))
                    if obj.get("key")!=task["key"] or obj.get("provider_match_id")!=mid: raise ValueError("CHECKPOINT_SCOPE")
                    receipt=obj["receipt"];data=Path(receipt["path"]).read_bytes()
                    if prev.sha(data)!=receipt["sha256"]: raise ValueError("CHECKPOINT_HASH")
                    results.append({"id":mid,"status":"REUSED"});continue
                try:
                    budget.reserve()
                    raw=provider.get_event_statistics(mid)
                except (ProviderFailure,ValueError) as exc:
                    results.append({"id":mid,"status":"STOPPED","reason":getattr(exc,"code",str(exc))});break
                if not isinstance(raw,dict) or str(raw.get("event_id"))!=mid: raise ValueError("EVENT_ID_CONFLICT")
                enriched=provider.enrich_from_statistics({},raw)
                values={}
                for field in TECH:
                    names=["first_half_"+s+"_corners" for s in ("home","away")] if field=="first_half_corners" else [s+"_"+field for s in ("home","away")]
                    value=pair([enriched.get(n) for n in names])
                    if value is not None: values[field]=list(value)
                obj={"key":task["key"],"provider_match_id":mid,"observed_at":datetime.now(timezone.utc).isoformat(),
                     "source_url":"https://sports.bzzoiro.com/api/v2/events/"+mid+"/stats/",
                     "values":values,"raw":raw,"promotion":"NO_GO"}
                receipt=write_isolated(obj,output/"evidence")
                prev.immutable(checkpoint,json.dumps({"key":task["key"],"provider_match_id":mid,"receipt":receipt},sort_keys=True).encode())
                results.append({"id":mid,"status":"COLLECTED","fields":list(values)})
        finally: provider.close()
    return {"status":"LOCAL_COLLECTION_ONLY","results":results,"promotion":"NO_GO","r2_writes":0,"postgresql_writes":0}

def run(output,allow_r2=False,live=False,domestic_map=None):
    m,p,objects,rows,audit=ready.audit(ready.MANIFEST,ready.PLAN)
    rows,counts=ev.recover(rows,ev.evidence_index(ev.V510))
    report={"status":"LOCAL_RECOVERY","recovered":counts,"promotion":"NO_GO","r2_writes":0,"postgresql_writes":0}
    if allow_r2:
        from app.storage.r2 import R2ObjectStore
        store=R2ObjectStore()
        try: report["r2_evidence"]=r2_evidence(rows,store)
        finally: store.client.close()
    grouped=defaultdict(list)
    for row in rows: grouped[(row["league"],row["season"])].append(row)
    report["partitions"]=[{"league":l,"season":s,"parquet":prev.parquet(part,Path(output)/"partitions")} for (l,s),part in sorted(grouped.items())]
    if live:
        bulletin=fetch_bulletin(output)
        report["bulletin"]=write_isolated(bulletin,Path(output)/"bulletin")
        bp=ev.bulletin_plan(rows,bulletin,100,domestic_map)
        report["technical_plan"]=write_isolated(bp,Path(output)/"plans")
        report["bulletin_summary"]={k:v for k,v in bp.items() if k not in {"samples","review","planned_direct_stats","unresolved_tasks"}}
        report["bulletin_matches"]=len(bulletin["matches"])
        report["bulletin_failures"]=bulletin["failures"]
    return {**report,"manifest":write_isolated(report,Path(output)/"manifests")}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--recover",action="store_true")
    p.add_argument("--allow-r2-read",action="store_true")
    p.add_argument("--live-bulletin",action="store_true")
    p.add_argument("--domestic-map",type=Path)
    p.add_argument("--collect-plan",type=Path)
    p.add_argument("--allow-provider-requests",action="store_true")
    p.add_argument("--approvals",type=Path)
    p.add_argument("--max-requests",type=int,default=100)
    p.add_argument("--output",type=Path,default=Path(".local/v518"))
    a=p.parse_args()
    if a.collect_plan:
        if not a.allow_provider_requests or not a.approvals: p.error("explicit provider approval required")
        result=collect(a.collect_plan,a.approvals,a.output,a.max_requests)
    elif a.recover:
        result=run(a.output,a.allow_r2_read,a.live_bulletin,json.loads(a.domestic_map.read_text(encoding="utf-8-sig")) if a.domestic_map else None)
    else: result={"status":"DRY_RUN","promotion":"NO_GO"}
    print(json.dumps({k:v for k,v in result.items() if k!="partitions"},ensure_ascii=False))
if __name__=="__main__": main()
