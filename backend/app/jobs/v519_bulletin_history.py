"""Pinned bulletin coverage, exact domestic identity discovery, bounded local enrichment."""
from collections import defaultdict, Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import argparse
import json

from app.jobs import v518_technical as old, v517_evidence as ev, v516_readiness as ready
from app.jobs import v515_archive as stage, v514_history as txt, v512_history as prev
from app.jobs.dynamic_team_history import write_isolated, ISTANBUL
from app.jobs.dynamic_team_identity import event_league, event_side, positive_id
from app.jobs.v511_inventory import norm, pair
from app.archive.team_identity import resolve_verified_team_id
from app.archive.bzzoiro_reader import BZZOIRO_LEAGUE_IDS, BZZOIRO_SEASON_IDS
from app.jobs.v510_three_league_archive import SEASONS
from app.providers.bzzoiro import BzzoiroProvider
from app.providers.base import ProviderFailure

MANIFEST=Path(".local/v518/manifests/449b1df790b49f916dacc218f2405bb3c14807b518dbb9221c779fda310a6ab4.json")
BULLETIN=Path(".local/v518/bulletin/b09f9ee5623b5547bc10c6b242a5fff4ca5565b554b73c25a743c39900c78708.json")
LEAGUES={**BZZOIRO_LEAGUE_IDS,"pt.1":"2","nl.1":"10","sco.1":"13"}
SEASON_IDS={**BZZOIRO_SEASON_IDS,**{(lg,f"{y}-{y+1}"):s for lg in ("pt.1","nl.1","sco.1") for y,s in SEASONS[LEAGUES[lg]].items()}}
TECH=ev.TECH

def load(manifest,bulletin):
    m=txt.checked_json(manifest);b=txt.checked_json(bulletin)
    if m.get("status")!="LOCAL_RECOVERY" or m["bulletin"]["sha256"]!=Path(bulletin).stem:
        raise ValueError("INPUT_LINK")
    if len(b["matches"])!=54 or b.get("failures"):
        raise ValueError("BULLETIN_SCOPE")
    rows=[];seen=set()
    for part in m["partitions"]:
        for row in stage.read_receipt(part["parquet"],Path(manifest).parent.parent):
            k=ready.archive_key(row)
            if k in seen or k[:2]!=(part["league"],part["season"]): raise ValueError("INPUT_SCOPE")
            seen.add(k);rows.append(row)
    if len(rows)!=63231: raise ValueError("INPUT_COUNT")
    return rows,b

def side_token(row,side):
    return tuple(json.loads(row[side+"_identity"]))

def coverage(rows,bulletin):
    names=defaultdict(set); histories=defaultdict(list)
    for row in rows:
        if row["league"].startswith("uefa."): continue
        for side in ("home","away"):
            lg=row["league"]; token=side_token(row,side)
            names[norm(row[side+"_team"])].add((lg,token))
            histories[(lg,token)].append(row)
    fixtures=[]; targets={};review=[]
    for f in bulletin["matches"]:
        d=date.fromisoformat(f["date"]);lg=f["league_id"]
        for side in ("home","away"):
            name=f[side+"_team"]
            candidates=set(names.get(norm(name),set()))
            if not lg.startswith("uefa."):
                pid=resolve_verified_team_id(lg,name)
                candidates={x for x in candidates if x[0]==lg}
                if pid is not None: candidates.add((lg,("bzzoiro",pid)))
            else:
                # Restrict to supported domestic top tiers; exact name only.
                candidates={x for x in candidates if x[0] in LEAGUES}
                for domestic in LEAGUES:
                    pid=resolve_verified_team_id(domestic,name)
                    if pid is not None: candidates.add((domestic,("bzzoiro",pid)))
            entry={"fixture_id":f["id"],"fixture_date":d.isoformat(),"competition":lg,"team":name}
            if len(candidates)!=1:
                entry.update(status="IDENTITY_REVIEW",candidates=sorted(candidates))
                review.append(entry);fixtures.append(entry);continue
            domestic,token=next(iter(candidates))
            # Exact normalized-name matches are hypotheses, not verified cup identity.
            entry.update(domestic=domestic,identity=token,
                         status="DOMESTIC_CANDIDATE_REVIEW" if lg.startswith("uefa.") else "DOMESTIC_MATCH")
            games=sorted((x for x in histories[(domestic,token)] if x["date"]<d.isoformat()),key=lambda x:x["date"],reverse=True)[:20]
            entry["history_count"]=len(games)
            entry["latest_date"]=games[0]["date"] if games else None
            entry["missing"]={field:sum(pair([x.get("home_"+field),x.get("away_"+field)]) is None for x in games) for field in TECH}
            fixtures.append(entry)
            if domestic not in LEAGUES: continue
            key=(domestic,token,d.isoformat())
            targets.setdefault(key,entry)
    return fixtures,list(targets.values()),review

def validate_approval(path,bulletin):
    obj=json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if obj.get("scope")!="isolated_v519" or obj.get("approved") is not True or obj.get("bulletin_sha256")!=Path(bulletin).stem or not str(obj.get("review_reference","")).strip():
        raise ValueError("APPROVAL_REQUIRED")
    leagues=set(obj.get("leagues",[]))
    if not leagues or not leagues<=set(LEAGUES): raise ValueError("APPROVED_LEAGUES")
    # Cup candidate selection must be explicitly reviewed by operator.
    return leagues,obj.get("cup_identities",{})

class Session:
    def __init__(self,provider,budget,output):
        self.provider=provider;self.budget=budget;self.output=Path(output);self.attempts=0;self.reused=0
    def request(self,kind,params,call):
        key=prev.sha(json.dumps([kind,params],sort_keys=True).encode())
        ptr=self.output/"checkpoints"/(key+".json")
        if ptr.exists():
            pointer=json.loads(ptr.read_text(encoding="utf-8"))
            path=Path(pointer["path"])
            if not path.resolve().is_relative_to((self.output/"evidence").resolve()) or path.stem!=pointer["sha256"]: raise ValueError("CACHE_PATH")
            obj=txt.checked_json(path)
            if obj["kind"]!=kind or obj["params"]!=params: raise ValueError("CACHE_SCOPE")
            self.reused+=1;return obj
        self.budget.reserve();self.attempts+=1
        raw=call()
        obj={"kind":kind,"params":params,"raw":raw,"observed_at":datetime.now(timezone.utc).isoformat(),"promotion":"NO_GO"}
        receipt=write_isolated(obj,self.output/"evidence")
        prev.immutable(ptr,json.dumps(receipt,sort_keys=True).encode())
        return obj
    def events(self,league,season,team,begin,end):
        rows=[];offset=0
        for _ in range(20):
            args={"league_id":league,"season_id":season,"team_id":team,"status":"finished",
                  "date_from":begin.isoformat(),"date_to":end.isoformat(),"limit":200,"offset":offset}
            obj=self.request("events",args,lambda:self.provider.list_events(**{**args,"date_from":begin,"date_to":end}))
            page=obj["raw"];batch=page["results"]
            if not isinstance(batch,list) or len(batch)>200: raise ValueError("EVENT_PAGE")
            rows.extend((x,obj["observed_at"],prev.sha(json.dumps(obj,sort_keys=True,ensure_ascii=False,allow_nan=False).encode())) for x in batch)
            if not page.get("next"): return rows
            if not batch: raise ValueError("PAGINATION_STALLED")
            offset+=len(batch)
        raise ValueError("PAGE_LIMIT")

def normalized_event(raw,lg,season,team,cutoff):
    if event_league(raw)!=LEAGUES[lg]: raise ValueError("EVENT_LEAGUE")
    nested=raw.get("season")
    ids=[v for v in (raw.get("season_id"),nested.get("id") if isinstance(nested,dict) else None) if v is not None]
    if not ids or any(str(v)!=SEASON_IDS[(lg,season)] for v in ids): raise ValueError("EVENT_SEASON")
    mid=raw.get("id") or raw.get("event_id")
    if not positive_id(mid) or str(raw.get("status","")).upper() not in {"FINISHED","FINAL","FT"}: raise ValueError("EVENT_FINAL_STATUS")
    sides=[event_side(raw,s) for s in ("home","away")]
    if any(not p for p,n in sides) or sides[0][0]==sides[1][0]: raise ValueError("EVENT_SIDES")
    if team is not None and str(team) not in {p for p,n in sides}: raise ValueError("EVENT_TEAM")
    stamp=ev.aware(raw.get("event_date") or raw.get("kickoff_utc") or raw.get("start_time"))
    if stamp is None: raise ValueError("EVENT_DATE")
    day=stamp.astimezone(ISTANBUL).date()
    y=int(season[:4])
    if not date(y,7,1)<=day<min(cutoff,date(y+1,7,1)): raise ValueError("EVENT_DATE")
    score=pair([raw.get("home_score"),raw.get("away_score")])
    if score is None: raise ValueError("EVENT_SCORE")
    return (lg,season,day.isoformat(),("bzzoiro",int(sides[0][0])),("bzzoiro",int(sides[1][0]))),str(mid),score,sides

def identity_for(target,session,cutoff):
    lg=target["domestic"];token=target["identity"]
    if token[0]=="bzzoiro": return str(token[1])
    # Provider team catalogue may omit league membership. Require event proof later.
    obj=session.request("teams",{"league":LEAGUES[lg]},lambda:session.provider.list_teams(league_id=LEAGUES[lg]))
    ids={str(x["id"]) for x in obj["raw"] if positive_id(x.get("id")) and isinstance(x.get("name"),str)
         and norm(x["name"])==token[1] and (x.get("league_id") is None or str(x["league_id"])==LEAGUES[lg])}
    return next(iter(ids)) if len(ids)==1 else None

def merge_metrics(row,values,proof):
    record=dict(row);evidence=json.loads(row["field_evidence_json"]);added=0;conflicts=[]
    for field,value in values.items():
        old_value=pair([row.get("home_"+field),row.get("away_"+field)])
        if old_value is not None and old_value!=tuple(value):
            conflicts.append(field);continue
        if old_value is None:
            record["home_"+field],record["away_"+field]=value;added+=1
        evidence[field].append({**proof,"values":list(value),"regulation_verified":False})
        record[field+"_observed_at"]=min(ev.aware(x["observed_at"]) for x in evidence[field]).isoformat()
    record["field_evidence_json"]=json.dumps(evidence,sort_keys=True)
    return record,added,conflicts

def run(manifest,bulletin,output,approval=None,limit=100):
    rows,b=load(manifest,bulletin);fixtures,targets,review=coverage(rows,b)
    report={"status":"COVERAGE_ONLY","bulletin_matches":len(b["matches"]),"team_slots":len(fixtures),
            "unique_targets":len(targets),"identity_review":len(review),"slots_under_20":sum(x.get("history_count",0)<20 for x in fixtures),
            "coverage":write_isolated({"slots":fixtures,"promotion":"NO_GO"},Path(output)/"reports"),
            "provider_requests":0,"promotion":"NO_GO","r2_writes":0,"postgresql_writes":0}
    if not approval: return report
    allowed,cups=validate_approval(approval,bulletin)
    index={ready.archive_key(r):r for r in rows};aliases=defaultdict(list)
    for k,row in index.items():
        aliases[(k[:3],norm(row["home_team"]),norm(row["away_team"]))].append(k)
    pending=[];events={};conflicts=[];counts=Counter();target_results=[];blocked_ids=set()
    with old.Budget(Path(".local/v518/quota"),limit) as budget:
        # Reserve on EVERY low-level request, including pagination and failed attempts.
        class Metered(BzzoiroProvider):
            def _get(self,*args,**kwargs):
                # Session reserves once for each operation; pagination pages beyond
                # first are counted here instead, see session shim below.
                budget.reserve()
                return super()._get(*args,**kwargs)
        provider=Metered(base_url="https://sports.bzzoiro.com/api/v2/",cache_enabled=False,daily_request_limit=limit,requests_per_minute=30)
        class NoDoubleCharge:
            def reserve(self): pass
        session=Session(provider,NoDoubleCharge(),output)
        try:
            for target in sorted(targets,key=lambda x:(x["fixture_date"],x["team"])):
                lg=target["domestic"]
                if lg not in allowed: continue
                if target["competition"].startswith("uefa.") and cups.get(target["team"])!=lg:
                    target_results.append({"team":target["team"],"status":"CUP_REVIEW_REQUIRED"});continue
                cutoff=min(date.fromisoformat(target["fixture_date"]),datetime.now(ISTANBUL).date())
                pid=identity_for(target,session,cutoff)
                if pid is None:
                    target_results.append({"team":target["team"],"status":"PROVIDER_ID_UNRESOLVED"});continue
                history=[]
                for y in (cutoff.year if cutoff.month>=7 else cutoff.year-1,(cutoff.year if cutoff.month>=7 else cutoff.year-1)-1):
                    season=f"{y}-{y+1}"
                    if (lg,season) not in SEASON_IDS: continue
                    begin=max(date(y,7,1),cutoff-timedelta(days=400))
                    end=min(cutoff-timedelta(days=1),date(y+1,6,30))
                    if end<begin: continue
                    for raw,stamp,digest in session.events(LEAGUES[lg],SEASON_IDS[(lg,season)],pid,begin,end):
                        try: k,mid,score,sides=normalized_event(raw,lg,season,pid,cutoff)
                        except ValueError as exc:
                            conflicts.append({"reason":str(exc),"team":target["team"]});continue
                        item=(k,mid,score,sides,stamp,digest)
                        history.append(item)
                unique={}
                bad=set()
                for item in history:
                    k,mid,score,*_=item
                    if mid in unique and unique[mid][:3]!=item[:3]: bad.add(mid)
                    unique[mid]=item
                recent=sorted((v for mid,v in unique.items() if mid not in bad),key=lambda x:x[0][2],reverse=True)[:20]
                target_results.append({"team":target["team"],"provider_team_id":pid,"league":lg,"history":len(recent)})
                for rank,item in enumerate(recent,1):
                    k,mid,score,sides,stamp,digest=item
                    if mid in events and events[mid][:3]!=item[:3]:
                        conflicts.append({"reason":"PROVIDER_EVENT_CONFLICT","id":mid});blocked_ids.add(mid);continue
                    events[mid]=item
                    pending.append((rank,mid))
            ranks={}
            for rank,mid in pending:ranks[mid]=min(rank,ranks.get(mid,rank))
            for mid in sorted(ranks,key=lambda x:(ranks[x],x)):
                if mid in blocked_ids: continue
                k,_,score,sides,stamp,digest=events[mid]
                row=index.get(k)
                if row is None:
                    candidates=aliases.get((k[:3],norm(sides[0][1]),norm(sides[1][1])),[])
                    if len(candidates)==1:
                        candidate=index[candidates[0]]
                        if all(side_token(candidate,s)==("name",norm(candidate[s+"_team"])) or side_token(candidate,s)==k[3+i] for i,s in enumerate(("home","away"))):
                            row=candidate;k=candidates[0]
                if row is None:
                    counts["history_not_in_archive"]+=1;continue
                if pair([row["home_score"],row["away_score"]])!=score:
                    conflicts.append({"reason":"SCORE_CONFLICT","id":mid,"key":k});continue
                if all(pair([row.get("home_"+f),row.get("away_"+f)]) is not None for f in TECH):
                    counts["already_complete"]+=1;continue
                obj=session.request("stats",{"id":mid},lambda:provider.get_event_statistics(mid))
                if str(obj["raw"].get("event_id"))!=mid: raise ValueError("STATS_ID")
                enriched=provider.enrich_from_statistics({},obj["raw"]);values={}
                for field in TECH:
                    names=["first_half_"+s+"_corners" for s in ("home","away")] if field=="first_half_corners" else [s+"_"+field for s in ("home","away")]
                    v=pair([enriched.get(n) for n in names])
                    if v is not None: values[field]=v
                proof={"observed_at":obj["observed_at"],"provider":"bzzoiro","provider_match_id":mid,
                       "source_url":"https://sports.bzzoiro.com/api/v2/events/"+mid+"/stats/",
                       "source_licence":"bzzoiro","input_sha256":prev.sha(json.dumps(obj,sort_keys=True,ensure_ascii=False).encode())}
                index[k],added,bad=merge_metrics(row,values,proof)
                counts["fields_added"]+=added;counts["stats_processed"]+=1
                if bad: conflicts.append({"reason":"TECHNICAL_CONFLICT","id":mid,"fields":bad})
        except (ProviderFailure,ValueError) as exc:
            report["stop_reason"]=getattr(exc,"code",str(exc))
        finally: provider.close()
        report["local_daily_attempts"]=json.loads(budget.path.read_text())["attempts"] if budget.path.exists() else 0
        report["cached_operations"]=session.reused
    grouped=defaultdict(list)
    for k,row in index.items(): grouped[k[:2]].append(row)
    report.update(status="ISOLATED_ENRICHMENT",counts=dict(counts),target_results=target_results,
                  conflicts=write_isolated({"issues":conflicts,"promotion":"NO_GO"},Path(output)/"review"),
                  partitions=[{"league":l,"season":s,"parquet":prev.parquet(part,Path(output)/"partitions")} for (l,s),part in sorted(grouped.items())])
    report.pop("provider_requests",None)
    return {**report,"manifest":write_isolated(report,Path(output)/"manifests")}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--manifest",type=Path,default=MANIFEST)
    p.add_argument("--bulletin",type=Path,default=BULLETIN)
    p.add_argument("--output",type=Path,default=Path(".local/v519"))
    p.add_argument("--allow-provider-requests",action="store_true")
    p.add_argument("--approvals",type=Path)
    p.add_argument("--max-requests",type=int,default=100)
    a=p.parse_args()
    if a.allow_provider_requests and not a.approvals:p.error("approval file required")
    result=run(a.manifest,a.bulletin,a.output,a.approvals if a.allow_provider_requests else None,a.max_requests)
    print(json.dumps({k:v for k,v in result.items() if k not in {"partitions","target_results"}},ensure_ascii=False))
if __name__=="__main__":main()
