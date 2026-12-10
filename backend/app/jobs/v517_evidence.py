"""Offline evidence recovery and bulletin technical collection planning.
No provider requests, real R2 writes, SQL, or deployment.
"""
from collections import defaultdict, Counter
from datetime import datetime, date, timezone
from pathlib import Path
import argparse
import json
import re
from urllib.parse import urlparse

from app.jobs import v516_readiness as ready, v515_archive as stage, v512_history as prev, v514_history as txt
from app.jobs.dynamic_team_history import write_isolated
from app.archive.team_identity import resolve_verified_team_id
from app.jobs.v511_inventory import norm, pair

V510=Path(".local/v510-archive/partitions")
TECH=ready.FIELDS[1:]


def aware(value):
    if not isinstance(value,str): return None
    try:
        d=datetime.fromisoformat(value.replace("Z","+00:00"))
        return d if d.utcoffset() is not None else None
    except ValueError:
        return None


def evidence_index(directory):
    index=defaultdict(list)
    for obj,rows,digest in prev.validate_partitions(directory):
        for row in rows:
            k=(row["canonical_league"],row["canonical_season"],row["date"],
               ("bzzoiro",row["home_provider_team_id"]),("bzzoiro",row["away_provider_team_id"]))
            index[k].append((row,digest))
    return index


def recover(rows,index):
    output=[];counts=Counter()
    for row in rows:
        k=ready.archive_key(row)
        evidence={f:[] for f in ready.FIELDS}
        for original,digest in index.get(k,[]):
            kickoff=aware(original.get("kickoff_utc"))
            if kickoff is None: continue
            mid=str(original["provider_match_id"])
            if not mid.isdigit(): continue
            for field in ready.FIELDS:
                actual=pair([original.get("first_half_"+side+"_corners") for side in ("home","away")]) if field=="first_half_corners" else pair([original.get("home_"+field),original.get("away_"+field)])
                expected=pair([row.get("home_"+field),row.get("away_"+field)])
                if actual is None or actual!=expected: continue
                # No fallback from technical timestamp to score timestamp.
                stamp=aware(original.get("observed_at" if field=="score" else "technical_observed_at"))
                if stamp is None or stamp<=kickoff: continue
                evidence[field].append({"observed_at":stamp.isoformat(),"provider":"bzzoiro",
                    "provider_match_id":mid,"source_url":"https://sports.bzzoiro.com/api/v2/events/"+mid+("/" if field=="score" else "/stats/"),
                    "source_licence":original.get("source_licence"),"input_sha256":digest,
                    "values":list(actual),"regulation_verified":original.get("regulation_verified") is True if field=="score" else False})
        record={**row,"field_evidence_json":json.dumps(evidence,sort_keys=True)}
        for field,proofs in evidence.items():
            stamp=min((aware(x["observed_at"]) for x in proofs),default=None)
            record[field+"_observed_at"]=stamp.isoformat() if stamp else None
            counts[field+"_observed"]+=int(stamp is not None)
        record["score_observed_at"]=record["score_observed_at"]
        # A general technical stamp would leak later data into earlier windows.
        record["technical_observed_at"]=None
        output.append(record)
    return output,dict(counts)


def safe_profile(rows,league,team_name,cutoff,window=20,*,provider_team_id=None,aliases=()):
    """Strict temporal coverage and separate descriptive source-reported preview."""
    from app.analysis.advanced_match_analysis import profile
    target=provider_team_id if provider_team_id is not None else resolve_verified_team_id(league,team_name)
    variants={norm(team_name),*(norm(n) for n in aliases)}
    selected=[];strict=[]
    for row in rows:
        if row["league"]!=league or row["date"]>=cutoff.date().isoformat(): continue
        sides=[]
        for side in ("home","away"):
            token=json.loads(row[side+"_identity"])
            sides.append((target is not None and token==["bzzoiro",target]) or
                         (norm(row[side+"_team"]) in variants and
                          (target is None or token[0]=="name" or token==["bzzoiro",target])))
        if sum(sides)!=1: continue
        base={**row,"id":json.dumps(ready.archive_key(row)),"regulation":pair([row["home_score"],row["away_score"]]),
              "observed_at":None,"technical_observed_at":None,"source_url":None}
        base["home_team" if sides[0] else "away_team"]=team_name
        for field in TECH:
            base[field]=pair([row.get("home_"+field),row.get("away_"+field)])
        selected.append(base)
        proof=json.loads(row["field_evidence_json"])
        eligible=[x for x in proof.get("score", []) if x["regulation_verified"] and aware(x["observed_at"])<cutoff]
        if not eligible: continue
        item={**base,"observed_at":min(aware(x["observed_at"]) for x in eligible)}
        for field in TECH:
            if not any(aware(x["observed_at"])<cutoff for x in proof[field]): item[field]=None
        # Existing engine has one technical timestamp; only already gated metrics
        # reach it. Use latest eligible metric evidence, never score fallback.
        stamps=[aware(x["observed_at"]) for field in TECH for x in proof[field] if aware(x["observed_at"])<cutoff]
        item["technical_observed_at"]=max(stamps,default=None)
        strict.append(item)
    return {"preview":profile(selected,team_name,cutoff,False,window),
            "strict":profile(strict,team_name,cutoff,True,window),"publishable":False,
            "label":"ISOLATED_SOURCE_REPORTED_PREVIEW"}


def bulletin_plan(rows,bulletin,budget=100,domestic_map=None):
    if not 0<=budget<=6000: raise ValueError("PLAN_BUDGET")
    domestic_map=domestic_map or {}
    matches=bulletin["matches"]
    if len(matches)>500: raise ValueError("BULLETIN_LIMIT")
    tasks={};review=[];samples=[]
    for fixture in sorted(matches,key=lambda x:str(x.get("start_time") or x.get("date"))):
        day=date.fromisoformat(fixture.get("date") or datetime.fromisoformat(fixture["start_time"].replace("Z","+00:00")).astimezone(ready.cutoff_at(date.today()).tzinfo).date().isoformat())
        league=fixture["league_id"]
        for side in ("home","away"):
            name=fixture[side+"_team"]
            domestic=domestic_map.get(name) if league.startswith("uefa.") else league
            if not domestic or domestic.startswith("uefa."):
                review.append({"team":name,"reason":"DOMESTIC_IDENTITY_REQUIRED","fixture":fixture.get("id")});continue
            pid=resolve_verified_team_id(domestic,name)
            eligible=[]
            for row in rows:
                if row["league"]!=domestic or row["date"]>=day.isoformat(): continue
                if any(norm(row[s+"_team"])==norm(name) or (pid is not None and json.loads(row[s+"_identity"])==["bzzoiro",pid]) for s in ("home","away")):
                    eligible.append(row)
            eligible.sort(key=lambda x:x["date"],reverse=True)
            recent=eligible[:20]
            samples.append({"team":name,"league":domestic,"fixture_date":day.isoformat(),"available":len(recent),
                            "missing":{f:sum(pair([r.get("home_"+f),r.get("away_"+f)]) is None for r in recent) for f in TECH}})
            if len(recent)<20: review.append({"team":name,"reason":"HISTORY_DISCOVERY_REQUIRED","available":len(recent)})
            for rank,row in enumerate(recent,1):
                missing=[f for f in TECH if pair([row.get("home_"+f),row.get("away_"+f)]) is None]
                if not missing: continue
                k=ready.archive_key(row); identifier=json.dumps(k)
                task=tasks.setdefault(identifier,{"key":k,"home":row["home_team"],"away":row["away_team"],
                            "missing":missing,"rank":rank,"teams":[],"provider_match_id":None})
                task["rank"]=min(rank,task["rank"])
                if name not in task["teams"]: task["teams"].append(name)
                proof=json.loads(row.get("field_evidence_json","{}")).get("score",[])
                ids={p["provider_match_id"] for p in proof if p.get("provider")=="bzzoiro"}
                if len(ids)==1: task["provider_match_id"]=next(iter(ids))
    ordered=sorted(tasks.values(),key=lambda t:(t["rank"],-len(t["teams"]),-len(t["missing"]),str(t["key"])))
    resolved=[t for t in ordered if t["provider_match_id"]]
    return {"status":"PLAN_ONLY","samples":samples,"review":review,"missing_match_candidates":len(ordered),
            "direct_stats_candidates":len(resolved),"identity_discovery_required":len(ordered)-len(resolved),
            "planned_direct_stats":resolved[:budget],"deferred_direct_stats":len(resolved[budget:]),
            "unresolved_tasks":[t for t in ordered if not t["provider_match_id"]],
            "request_budget":budget,"provider_requests":0,"promotion":"NO_GO",
            "note":"Budget applies only to planned stats requests; discovery and account-wide quota not yet approved."}


def conflicts(review,output):
    prior=review["prior_issues"]
    items=[]
    for item in prior:
        if "score" not in item["conflicts"]: continue
        k=item["key"]
        from app.archive.team_identity import VERIFIED_TEAM_IDS
        names=[[n for (lg,n),pid in VERIFIED_TEAM_IDS.items() if lg==k[0] and token==["bzzoiro",pid]] for token in k[3:]]
        items.append({"key":k,"team_aliases":names,"original_scores":item["conflicts"]["score"],
                      "source_receipts":item["receipts"],"status":"UNRESOLVED",
                      "required_evidence":["official Bundesliga match report","independent provider report",
                        "exact date and ordered teams","explicit regulation score","captured evidence SHA-256"]})
    return write_isolated({"status":"CONFLICT_EVIDENCE_QUEUE","items":items,"promotion":"NO_GO"},output)


def execute(manifest,plan,v510,output,bulletin=None,domestic_map=None,budget=100):
    m,p,objects,rows,audit=ready.audit(manifest,plan)
    recovered,counts=recover(rows,evidence_index(v510))
    grouped=defaultdict(list)
    for row in recovered: grouped[(row["league"],row["season"])].append(row)
    receipts=[{"league":l,"season":s,"parquet":prev.parquet(part,Path(output)/"partitions")}
              for (l,s),part in sorted(grouped.items())]
    samples=[]
    for league,name in (("en.pl","Arsenal"),("es.1","FC Barcelona"),("pt.1","Benfica"),("nl.1","PSV Eindhoven"),("sco.1","Celtic")):
        result=safe_profile(recovered,league,name,ready.cutoff_at(prev.CUTOFF))
        samples.append({"league":league,"team":name,"preview_windows":{k:v["matches"] for k,v in result["preview"]["windows"].items()},
                        "strict_eligible":result["strict"]["coverage"]["eligible"]})
    review=txt.checked_json(Path(m["review"]["path"]))
    queue=conflicts(review,Path(output)/"review")
    bp=bulletin_plan(recovered,bulletin,budget,domestic_map) if bulletin is not None else {"status":"BULLETIN_INPUT_REQUIRED","provider_requests":0}
    report={"status":"ISOLATED_EVIDENCE_RECOVERY_COMPLETE","rows":len(recovered),"recovered":counts,
            "partitions":receipts,"analysis_samples":samples,"conflict_queue":queue,
            "bulletin_plan":write_isolated(bp,Path(output)/"plans"),"bulletin_status":bp["status"],
            "promotion":"NO_GO","r2_writes":0,"postgresql_writes":0,
            "note":"Only pinned V5.10 originals recovered; OpenFootball and other R2 observation times remain unknown. No independent final verification."}
    return {**report,"manifest":write_isolated(report,Path(output)/"manifests")}


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--recover",action="store_true")
    p.add_argument("--manifest",type=Path,default=ready.MANIFEST)
    p.add_argument("--plan",type=Path,default=ready.PLAN)
    p.add_argument("--v510",type=Path,default=V510)
    p.add_argument("--output",type=Path,default=Path(".local/v517"))
    p.add_argument("--bulletin",type=Path)
    p.add_argument("--domestic-map",type=Path)
    p.add_argument("--budget",type=int,default=100)
    a=p.parse_args(argv)
    load=lambda path:json.loads(path.read_text(encoding="utf-8-sig")) if path else None
    result=execute(a.manifest,a.plan,a.v510,a.output,load(a.bulletin),load(a.domestic_map),a.budget) if a.recover else {"status":"DRY_RUN","promotion":"NO_GO"}
    print(json.dumps({k:v for k,v in result.items() if k!="partitions"},ensure_ascii=False))
    return 0

if __name__=="__main__":
    raise SystemExit(main())
