"""Final local release workflow. No production writes or deploy.
Uses frozen bulletin; never marks unverified score as independently verified.
"""
from collections import defaultdict,Counter
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
import argparse
import json
import re
import time

from app.jobs import v519_bulletin_history as old, v518_technical as tech
from app.jobs import v517_evidence as ev, v516_readiness as ready, v515_archive as stage
from app.jobs import v512_history as prev, v514_history as txt
from app.jobs.dynamic_team_history import write_isolated,ISTANBUL
from app.jobs.dynamic_team_identity import positive_id
from app.jobs.v511_inventory import norm,pair
from app.archive.team_identity import resolve_verified_team_id
from app.providers.bzzoiro import BzzoiroProvider
from app.providers.base import ProviderFailure, ProviderUnavailable

TECH=old.TECH
LEAGUES=old.LEAGUES
OUTPUT=Path(".local/v6-final")

# Explicit source-name translations; not fuzzy club matching.
ALIASES={
 "Atletico Madrid":("es.1",("Atlético Madrid","Club Atlético de Madrid")),
 "FC Arsenal":("en.pl",("Arsenal","Arsenal FC")),
 "FC Liverpool":("en.pl",("Liverpool FC","Liverpool")),
 "Fenerbahçe SK":("tr.1",("Fenerbahçe",)),
 "Inter Mailand":("it.1",("Inter","FC Internazionale Milano")),
 "AC Mailand":("it.1",("AC Milan","Milan")),
 "Ajax Amsterdam":("nl.1",("Ajax","AFC Ajax")),
 "Atalanta Bergamo":("it.1",("Atalanta","Atalanta BC")),
 "Benfica Lissabon":("pt.1",("Benfica","SL Benfica")),
 "Besiktas Istanbul":("tr.1",("Beşiktaş","Beşiktaş JK")),
 "Brighton & Hove Albion F.C.":("en.pl",("Brighton & Hove Albion","Brighton & Hove Albion FC")),
 "Celtic Glasgow":("sco.1",("Celtic","Celtic FC")),
 "FC Getafe":("es.1",("Getafe","Getafe CF")),
 "FC Twente Enschede":("nl.1",("FC Twente","Twente")),
 "Heart of Midlothian FC":("sco.1",("Heart of Midlothian","Hearts")),
 "Juventus Turin":("it.1",("Juventus","Juventus FC")),
 "Olympique Lyon":("fr.1",("Olympique Lyonnais",)),
 "Stade Rennes":("fr.1",("Rennes","Stade Rennais","Stade Rennais FC 1901")),
 "VV Sint-Truiden":("be.1",("Sint-Truidense VV","STVV")),
}
def identity_candidates(slots, catalogs):
    """Exact name or existing reviewed ID, no fuzzy acceptance.
    Cup candidates require operator-confirmed domestic scope.
    """
    out=[]
    for slot in slots:
        name=slot["team"]; candidates=set()
        for lg,teams in catalogs.items():
            if not slot["competition"].startswith("uefa.") and lg!=slot["competition"]: continue
            aliases=ALIASES.get(name)
            if aliases and lg!=aliases[0]: continue
            variants=(name,*(aliases[1] if aliases else ()))
            mapped={resolve_verified_team_id(lg,n) for n in variants}-{None}
            if len(mapped)>1: continue
            for row in teams:
                if not positive_id(row.get("id")) or not isinstance(row.get("name"),str): continue
                pid=int(row["id"])
                if row.get("league_id") is not None and str(row["league_id"])!=LEAGUES[lg]: continue
                if norm(row["name"]) in {norm(n) for n in variants} or pid in mapped:
                    candidates.add((lg,pid))
        out.append({**slot,"provider_candidates":sorted(candidates)})
    return out

def approval(path):
    obj=json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if obj.get("scope")!="isolated_v6_final" or obj.get("approved") is not True or obj.get("bulletin_sha256")!=old.BULLETIN.stem:
        raise ValueError("APPROVAL_SCOPE")
    if not str(obj.get("review_reference","")).strip(): raise ValueError("SOURCE_REVIEW_REQUIRED")
    allowed=set(obj.get("leagues",[]))
    if not allowed or not allowed<=set(LEAGUES): raise ValueError("LEAGUE_APPROVAL")
    quota=obj.get("confirmed_remaining_requests")
    if type(quota) is not int or not 1<=quota<=6500: raise ValueError("CONFIRMED_QUOTA_REQUIRED")
    return obj,allowed,quota

def choose(slot,cups,allow_exact=False):
    candidates=slot["provider_candidates"]
    if slot["competition"].startswith("uefa."):
        approved=cups.get(slot["team"])
        if not isinstance(approved,dict):
            return candidates[0] if allow_exact and len(candidates)==1 else None
        selected=(approved.get("league"),approved.get("provider_team_id"))
        return selected if selected in candidates else None
    return candidates[0] if len(candidates)==1 else None

def retry_unavailable(call, *, sleep=time.sleep):
    """Only transient provider unavailability is retried; 404 is not."""
    for attempt in range(3):
        try: return call()
        except ProviderUnavailable as exc:
            if "HTTP 404" in str(exc) or attempt==2: raise
            sleep(2**attempt)

def candidate_row(k,mid,score,sides,stamp,digest,index,blocked):
    """Accept only an exact, dated, source-reported candidate; no fuzzy merge.
    Hold same ordered pair on alternate dates, possible aliases, prior issues.
    """
    if k in blocked or k in index: return None,"EXISTING_OR_BLOCKED"
    if date.fromisoformat(k[2])>=prev.CUTOFF: return None,"ARCHIVE_CUTOFF"
    observed=ev.aware(stamp)
    if observed is None or observed.astimezone(ISTANBUL).date()<=date.fromisoformat(k[2]): return None,"OBSERVATION_TIME"
    if not positive_id(mid) or not re.fullmatch(r"[a-f0-9]{64}",digest): return None,"EVIDENCE"
    if pair(score) is None: return None,"SCORE"
    for i,(_,name) in enumerate(sides):
        if resolve_verified_team_id(k[0],name) not in (None,k[i+3][1]): return None,"IDENTITY_CONFLICT"
    for existing in blocked:
        if existing[:2]==k[:2] and (existing[3:]==k[3:] or existing[3:]==k[3:][::-1] and existing[2]==k[2]):
            return None,"PRIOR_QUARANTINE_PAIR"
    for key,row in index.items():
        if key[:2]!=k[:2]: continue
        same=[]
        for side,i in (("home",0),("away",1)):
            token=key[3+i]
            name=row[side+"_team"]
            same.append(token==k[3+i] or stage.hint(name)==stage.hint(sides[i][1]))
        if all(same): return None,"POSSIBLE_EXISTING_FIXTURE_OR_DATE"
        if key[2]==k[2] and (key[3:]==k[3:][::-1] or
           all(stage.hint(row[side+"_team"])==stage.hint(sides[i][1]) for side,i in (("home",1),("away",0)))):
            return None,"POSSIBLE_REVERSED_FIXTURE"
        for side,i in (("home",0),("away",1)):
            token=key[3+i]
            if norm(row[side+"_team"])==norm(sides[i][1]) and token[0]=="bzzoiro" and token!=k[3+i]:
                return None,"IDENTITY_CONFLICT"
    source="https://sports.bzzoiro.com/api/v2/events/"+str(mid)+"/"
    proof={"observed_at":stamp,"provider":"bzzoiro","provider_match_id":str(mid),"source_url":source,
           "source_licence":"bzzoiro","input_sha256":digest,"values":list(score),"regulation_verified":False}
    evidence={f:[] for f in ready.FIELDS};evidence["score"]=[proof]
    row={"league":k[0],"season":k[1],"date":k[2],"home_team":sides[0][1],"away_team":sides[1][1],
         "home_identity":json.dumps(k[3]),"away_identity":json.dumps(k[4]),
         "sources":["bzzoiro"],"receipts":[source+"@"+digest],"independent_final_verified":False,
         "regulation_verified":False,"promotion":"NO_GO","field_evidence_json":json.dumps(evidence,sort_keys=True),
         "score_observed_at":stamp,"technical_observed_at":None,"home_score":score[0],"away_score":score[1]}
    for f in TECH:
        row["home_"+f]=row["away_"+f]=row[f+"_observed_at"]=None
    if ready.archive_key(row)!=k: raise ValueError("NEW_ROW_SCOPE")
    return row,None

def collect(rows,slots,grant,allowed,limit,output,provider_factory=None):
    """One shared low-level request budget; durable response cache.
    Process each target's stats before discovering the next target.
    """
    index={ready.archive_key(r):r for r in rows}
    aliases=defaultdict(list)
    for k,r in index.items(): aliases[(k[:3],norm(r["home_team"]),norm(r["away_team"]))].append(k)
    blocked=set()
    base=txt.checked_json(ready.MANIFEST)
    review=txt.checked_json(Path(base["review"]["path"]))
    prior=review["prior_issues"]+review["issues"]
    for item in prior:
        k=item["key"];blocked.add((*k[:3],tuple(k[3]),tuple(k[4])))
    results=[];issues=[];counts=Counter(); catalogs={}; seen_events={}; done=set()
    with tech.Budget(Path(".local/v518/quota"),limit) as budget:
        before=json.loads(budget.path.read_text())["attempts"] if budget.path.exists() else 0
        class Metered(BzzoiroProvider):
            def _get(self,*a,**kw):
                def attempt():
                    budget.reserve()
                    return super(Metered,self)._get(*a,**kw)
                return retry_unavailable(attempt)
        provider=(provider_factory or Metered)(base_url="https://sports.bzzoiro.com/api/v2/",cache_enabled=False,
                       daily_request_limit=limit,requests_per_minute=30)
        class NoDouble:
            def reserve(self): pass
        session=old.Session(provider,NoDouble(),output)
        try:
            for lg in sorted(allowed):
                try:
                    obj=session.request("teams",{"league":LEAGUES[lg]},lambda:provider.list_teams(league_id=LEAGUES[lg]))
                except ProviderUnavailable as exc:
                    issues.append({"reason":"CATALOG_UNAVAILABLE","league":lg,"detail":str(exc)});continue
                catalogs[lg]=obj["raw"]
            resolved=identity_candidates(slots,catalogs)
            for slot in sorted(resolved,key=lambda x:(not x["competition"].startswith("uefa."),x["fixture_date"],x["team"],x["competition"])):
                selected=choose(slot,grant.get("cup_identities",{}),grant.get("allow_exact_cup_candidates") is True)
                if selected is None:
                    results.append({**slot,"status":"IDENTITY_REVIEW_REQUIRED"});continue
                lg,pid=selected
                cutoff=min(date.fromisoformat(slot["fixture_date"]),datetime.now(ISTANBUL).date())
                target=(lg,pid,cutoff)
                if target in done:
                    results.append({**slot,"status":"HISTORY_REUSED","provider_team_id":pid,"domestic":lg});continue
                done.add(target);history={}
                y=cutoff.year if cutoff.month>=7 else cutoff.year-1
                bad=set()
                for year in (y,y-1):
                    season=f"{year}-{year+1}"
                    if (lg,season) not in old.SEASON_IDS: continue
                    begin=max(date(year,7,1),cutoff-timedelta(days=450))
                    end=min(cutoff-timedelta(days=1),date(year+1,6,30))
                    if end<begin: continue
                    try:
                        page_rows=session.events(LEAGUES[lg],old.SEASON_IDS[(lg,season)],str(pid),begin,end)
                    except ProviderUnavailable as exc:
                        issues.append({"reason":"HISTORY_UNAVAILABLE","team":slot["team"],"season":season,"detail":str(exc)})
                        counts["history_unavailable"]+=1;continue
                    for raw,stamp,digest in page_rows:
                        try: k,mid,score,sides=old.normalized_event(raw,lg,season,pid,cutoff)
                        except (ValueError,KeyError,TypeError) as exc:
                            issues.append({"reason":"EVENT_REJECTED","detail":str(exc),"team":slot["team"]});continue
                        item=(k,mid,score,sides,stamp,digest)
                        if mid in history and history[mid][:3]!=item[:3]: bad.add(mid)
                        if mid in seen_events and seen_events[mid]!=item[:3]: bad.add(mid)
                        history[mid]=item
                        seen_events[mid]=item[:3]
                recent=sorted((x for mid,x in history.items() if mid not in bad),key=lambda x:x[0][2],reverse=True)[:20]
                if not recent:
                    results.append({**slot,"status":"EVENT_IDENTITY_UNPROVEN"});continue
                sample=[]
                for k,mid,score,sides,stamp,digest in recent:
                    if k in blocked:
                        issues.append({"reason":"PRIOR_QUARANTINE","id":mid});continue
                    row=index.get(k)
                    if row is None:
                        matches=aliases.get((k[:3],norm(sides[0][1]),norm(sides[1][1])),[])
                        if len(matches)==1:
                            candidate=index[matches[0]]
                            if all(old.side_token(candidate,s)==("name",norm(candidate[s+"_team"])) or old.side_token(candidate,s)==k[3+i] for i,s in enumerate(("home","away"))):
                                row=candidate;k=matches[0]
                    if row is None:
                        counts["history_not_in_archive"]+=1
                        row,reason=candidate_row(k,mid,score,sides,stamp,digest,index,blocked)
                        if row is None:
                            issues.append({"reason":"NEW_HISTORY_REVIEW","detail":reason,"key":k,"id":mid,"score":score,
                                           "names":[sides[0][1],sides[1][1]],"observed_at":stamp,"evidence_sha256":digest})
                            counts["new_history_held"]+=1;continue
                        index[k]=row
                        aliases[(k[:3],norm(row["home_team"]),norm(row["away_team"]))].append(k)
                        counts["new_source_reported_candidates"]+=1
                    if k in blocked or pair([row["home_score"],row["away_score"]])!=score:
                        issues.append({"reason":"SCORE_OR_PRIOR_CONFLICT","id":mid,"key":k});continue
                    if any(pair([row.get("home_"+f),row.get("away_"+f)]) is None for f in TECH):
                        try:
                            obj=session.request("stats",{"id":mid},lambda:provider.get_event_statistics(mid))
                        except ProviderUnavailable as exc:
                            issues.append({"reason":"STATS_UNAVAILABLE","id":mid,"detail":str(exc)})
                            counts["stats_unavailable"]+=1;sample.append(index[k]);continue
                        if str(obj["raw"].get("event_id"))!=mid: raise ValueError("STATS_ID")
                        enriched=provider.enrich_from_statistics({},obj["raw"]);values={}
                        for f in TECH:
                            names=["first_half_"+s+"_corners" for s in ("home","away")] if f=="first_half_corners" else [s+"_"+f for s in ("home","away")]
                            value=pair([enriched.get(n) for n in names])
                            if value is not None: values[f]=value
                        proof={"observed_at":obj["observed_at"],"provider":"bzzoiro","provider_match_id":mid,
                               "source_url":"https://sports.bzzoiro.com/api/v2/events/"+mid+"/stats/",
                               "source_licence":"bzzoiro","input_sha256":prev.sha(json.dumps(obj,sort_keys=True,ensure_ascii=False,allow_nan=False).encode())}
                        index[k],added,conflicts=old.merge_metrics(row,values,proof)
                        counts["fields_added"]+=added
                        counts["stats_processed"]+=1
                        if conflicts: issues.append({"reason":"TECHNICAL_CONFLICT","id":mid,"fields":conflicts})
                    sample.append(index[k])
                windows={}
                for n in (5,10,20):
                    part=sample[:n]
                    windows[str(n)]={"matches":len(part),"coverage":{f:sum(pair([r.get("home_"+f),r.get("away_"+f)]) is not None for r in part) for f in TECH}}
                results.append({**slot,"status":"HISTORY_CHECKED","provider_team_id":pid,"domestic":lg,
                                "provider_history":len(recent),"windows":windows})
        except (ProviderFailure,ValueError) as exc:
            counts["stopped"]=1;issues.append({"reason":"STOPPED","code":getattr(exc,"code",type(exc).__name__),"detail":str(exc)})
        finally: provider.close()
        after=json.loads(budget.path.read_text())["attempts"] if budget.path.exists() else before
        counts["requests_this_run"]=after-before
        counts["cached_operations"]=session.reused
    return list(index.values()),results,issues,dict(counts)

def finish(rows,slots,results,issues,counts,output):
    groups=defaultdict(list);keys=set();coverage=Counter()
    for row in rows:
        k=ready.archive_key(row)
        if k in keys: raise ValueError("DUPLICATE_OUTPUT")
        keys.add(k);groups[k[:2]].append(row)
        for f in ready.FIELDS: coverage[f]+=int(pair([row.get("home_"+f),row.get("away_"+f)]) is not None)
    receipts=[]
    for (lg,se),part in sorted(groups.items()):
        receipt=prev.parquet(part,Path(output)/"partitions")
        if stage.read_receipt(receipt,output)!=part: raise ValueError("OUTPUT_READBACK")
        receipts.append({"league":lg,"season":se,"parquet":receipt})
    # Real engine descriptive math; no claim of frontend browser test.
    samples=[]
    for lg,name in (("en.pl","Arsenal"),("es.1","FC Barcelona"),("de.bl1","FC Bayern München"),("tr.1","Galatasaray")):
        p=ev.safe_profile(rows,lg,name,ready.cutoff_at(date.today()))
        samples.append({"league":lg,"team":name,"preview_windows":p["preview"]["windows"],
                        "technical_windows":p["preview"]["technical_windows"],"strict_eligible":p["strict"]["coverage"]["eligible"]})
    detail=write_isolated({"slots":slots,"collection":results,"issues":issues,"samples":samples,"promotion":"NO_GO"},Path(output)/"reports")
    blockers=["EIGHT_PRIOR_SCORE_CONFLICTS_UNRESOLVED","INDEPENDENT_FINAL_VERIFICATION",
              "PRODUCTION_REUSE_PERMISSION_REVIEW","LIVE_READER_INTEGRATION_AND_BROWSER_QA_NOT_RUN",
              "OPERATOR_PRODUCTION_APPROVAL_REQUIRED"]
    if len(results)<len(slots) or any(x.get("status") not in {"HISTORY_CHECKED","HISTORY_REUSED"} for x in results) or any(x.get("status")=="HISTORY_CHECKED" and (x["windows"]["20"]["matches"]<20 or any(v<20 for v in x["windows"]["20"]["coverage"].values())) for x in results): blockers.append("BULLETIN_IDENTITY_OR_COVERAGE_INCOMPLETE")
    if counts.get("stopped"): blockers.append("COLLECTION_STOPPED")
    if counts.get("history_unavailable") or counts.get("stats_unavailable"): blockers.append("PROVIDER_PARTIAL_FAILURE")
    if counts.get("new_source_reported_candidates"): blockers.append("NEW_CANDIDATES_INDEPENDENT_REVIEW")
    if not counts.get("fields_added"): blockers.append("NO_NEW_TECHNICAL_FIELDS")
    report={"status":"FINAL_LOCAL_REVIEW","promotion":"NO_GO","rows":len(rows),"coverage":dict(coverage),
            "partitions":receipts,"parquet_bytes":sum(x["parquet"]["bytes"] for x in receipts),
            "bulletin_slots":len(slots),"collection_results":len(results),"counts":counts,
            "detail":detail,"blockers":blockers,"r2_writes":0,"postgresql_writes":0,"render_operations":0}
    manifest=write_isolated(report,Path(output)/"manifests")
    plan={"status":"PROPOSED_ONLY","archive_sha256":manifest["sha256"],"objects":[
        {"proposed_key":"staging/v6/season="+x["season"]+"/league="+x["league"]+"/"+x["parquet"]["sha256"]+".parquet",**x["parquet"]} for x in receipts],
        "overwrite":False,"delete":False,"blockers":blockers,"promotion":"NO_GO"}
    return {**report,"manifest":manifest,"transfer_plan":write_isolated(plan,Path(output)/"plans")}

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run",action="store_true")
    p.add_argument("--discover-cached",action="store_true",help="Read verified saved team catalogues; zero provider calls")
    p.add_argument("--approvals",type=Path)
    p.add_argument("--max-requests",type=int,default=100)
    p.add_argument("--output",type=Path,default=OUTPUT)
    a=p.parse_args(argv)
    rows,b=old.load(old.MANIFEST,old.BULLETIN)
    slots,_,_=old.coverage(rows,b)
    if a.discover_cached:
        catalogs={}
        for lg,pid in LEAGUES.items():
            params={"league":pid}
            key=prev.sha(json.dumps(["teams",params],sort_keys=True).encode())
            ptr=a.output/"checkpoints"/(key+".json")
            if not ptr.exists(): continue
            receipt=json.loads(ptr.read_text(encoding="utf-8"))
            path=Path(receipt["path"])
            if not path.resolve().is_relative_to((a.output/"evidence").resolve()) or path.stem!=receipt["sha256"]: raise ValueError("CACHE_PATH")
            obj=txt.checked_json(path)
            if obj["kind"]!="teams" or obj["params"]!=params: raise ValueError("CACHE_SCOPE")
            catalogs[lg]=obj["raw"]
        resolved=identity_candidates(slots,catalogs)
        candidate_counts=Counter(len(x["provider_candidates"]) for x in resolved)
        report={"status":"CACHED_DISCOVERY","slots":resolved,"promotion":"NO_GO"}
        print(json.dumps({"status":"CACHED_DISCOVERY","counts":dict(candidate_counts),"catalogues":len(catalogs),"report":write_isolated(report,a.output/"reports"),"provider_requests":0},ensure_ascii=False))
        return
    if a.run:
        if not a.approvals:p.error("explicit source permission and quota approval required")
        grant,allowed,quota=approval(a.approvals)
        result=finish(rows,slots,[],[],{},a.output) if not allowed else None
        if result is None:
            enriched,results,issues,counts=collect(rows,slots,grant,allowed,min(a.max_requests,quota,500),a.output)
            result=finish(enriched,slots,results,issues,counts,a.output)
    else:
        result=finish(rows,slots,[],[],{},a.output)
    print(json.dumps({k:v for k,v in result.items() if k!="partitions"},ensure_ascii=False))
if __name__=="__main__":main()
