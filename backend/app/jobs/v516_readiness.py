"""Offline V5.16 archive audit and in-memory R2 protocol rehearsal.
No real R2 client, SQL, deploy or publication. Source-reported scores only.
"""
from collections import Counter, defaultdict
from datetime import date, datetime
import argparse
import io
import json
from pathlib import Path
import re
from uuid import uuid5, NAMESPACE_URL

from app.jobs import v515_archive as stage, v512_history as prev, v514_history as txt
from app.jobs.dynamic_team_history import write_isolated
from app.jobs.v511_inventory import norm, pair
from app.storage.r2 import InMemoryObjectStore
from app.analysis.advanced_match_analysis import profile
from app.analysis.r2_match_analysis import cutoff_at, stats

ROOT=Path(".local/v515")
MANIFEST=ROOT/"manifests/12d5f1fd79223f5122f50ad2140fb8857388bd46a1a9f4d26aefad71095f5943.json"
PLAN=ROOT/"plans/d187247ee669f5a2e03b3067f4ebb038480ec1a06a5ab35350ac5bf072ef8db4.json"
FIELDS=("score","corners","yellow_cards","red_cards","first_half_corners")


def classify(review):
    counts=Counter(); files=defaultdict(Counter)
    for row in review["parse_issues"]:
        reason=row.get("reason","UNKNOWN")
        if reason=="UNSCORED_FIXTURE": category="MISSING_SOURCE_SCORE"
        elif reason=="SPECIAL_RESULT_REVIEW": category="SPECIAL_RESULT_MANUAL_REVIEW"
        elif reason=="DATE_UNVERIFIED": category="DATE_EVIDENCE_MISSING"
        elif reason=="UNSUPPORTED_OR_UNPLAYED_ROW": category="UNSUPPORTED_OR_UNPLAYED"
        else: category="OTHER_REVIEW"
        counts[category]+=1
        files[(row["repo"],row["path"])][category]+=1
    return {"source_statuses":dict(Counter(x["status"] for x in review["source_reports"])),
            "row_categories":dict(counts),"files":[{"repo":r,"path":p,"categories":dict(c)}
               for (r,p),c in sorted(files.items())],
            "blocked":[x for x in review["source_reports"] if x["status"]=="BLOCKED"],
            "prior_score_conflicts":[x for x in review["prior_issues"] if "score" in x["conflicts"]],
            "identity_review_count":len(review["issues"])}


def archive_key(row):
    day=date.fromisoformat(row["date"])
    if day>=prev.CUTOFF: raise ValueError("CUTOFF")
    league,season=row["league"],row["season"]
    if not re.fullmatch(r"[a-z0-9.]+",league): raise ValueError("LEAGUE")
    if re.fullmatch(r"\d{4}",season):
        if league not in {"no.1","se.1"} or day.year!=int(season): raise ValueError("CALENDAR_SCOPE")
    elif re.fullmatch(r"\d{4}-\d{4}",season):
        y=int(season[:4])
        if season!=f"{y}-{y+1}" or not date(y,7,1)<=day<date(y+1,7,1): raise ValueError("SEASON")
    else: raise ValueError("SEASON")
    tokens=[]
    for side in ("home","away"):
        name=norm(row[side+"_team"])
        token=json.loads(row[side+"_identity"])
        if not isinstance(token,list) or len(token)!=2: raise ValueError("IDENTITY")
        if token[0]=="name":
            if token[1]!=name: raise ValueError("IDENTITY_NAME")
        elif token[0]!="bzzoiro" or type(token[1]) is not int or token[1]<=0:
            raise ValueError("IDENTITY")
        tokens.append(tuple(token))
    if tokens[0]==tokens[1]: raise ValueError("SAME_TEAM")
    if row.get("promotion")!="NO_GO" or row.get("independent_final_verified") is not False or row.get("regulation_verified") is not False:
        raise ValueError("UNPROVEN_VERIFICATION_FLAG")
    if not row.get("sources") or not row.get("receipts"): raise ValueError("PROVENANCE")
    for field in FIELDS:
        values=[row.get("home_"+field),row.get("away_"+field)]
        if pair(values) is None and (field=="score" or values!=[None,None]):
            raise ValueError("FIELD:"+field)
    return (league,season,row["date"],*tokens)


def audit(manifest_path,plan_path):
    manifest_path=Path(manifest_path);root=manifest_path.parent.parent
    m=txt.checked_json(manifest_path);p=txt.checked_json(plan_path)
    if m["status"]!="ISOLATED_ARCHIVE_READY_FOR_REVIEW" or p["status"]!="DRY_RUN_ONLY" or p["archive_sha256"]!=manifest_path.stem:
        raise ValueError("PLAN_SCOPE")
    if p.get("overwrite") is not False or p.get("delete") is not False:
        raise ValueError("UNSAFE_PLAN")
    keys=set();rows=[];objects={};coverage=Counter();names=defaultdict(set)
    for part in m["partitions"]:
        rec=part["parquet"];part_rows=stage.read_receipt(rec,root)
        target="staging/v515/season="+part["season"]+"/league="+part["league"]+"/"+rec["sha256"]+".parquet"
        if target in objects: raise ValueError("DUPLICATE_OBJECT")
        objects[target]=rec
        for row in part_rows:
            k=archive_key(row)
            if k[:2]!=(part["league"],part["season"]) or k in keys: raise ValueError("DUPLICATE_OR_SCOPE")
            keys.add(k);rows.append(row)
            for side,token in zip(("home","away"),k[3:]):
                names[(k[0],norm(row[side+"_team"]))].add(token)
            for field in FIELDS:
                coverage[field]+=int(row["home_"+field] is not None)
    expected={x["proposed_key"]:{k:v for k,v in x.items() if k!="proposed_key"} for x in p["objects"]}
    if len(expected)!=len(p["objects"]) or expected!=objects: raise ValueError("PLAN_OBJECT_MISMATCH")
    if len(rows)!=63231 or len(rows)!=m["counts"]["accepted"]: raise ValueError("ARCHIVE_COUNT")
    total=sum(x["bytes"] for x in objects.values())
    if total!=m["parquet_bytes"] or total!=p["parquet_bytes"]: raise ValueError("BYTE_COUNT")
    for field in FIELDS[1:]:
        if len(rows)-coverage[field]!=m["counts"]["missing_"+field]: raise ValueError("COVERAGE")
    review=txt.checked_json(Path(m["review"]["path"]))
    if Path(m["review"]["path"]).stem!=m["review"]["sha256"]: raise ValueError("REVIEW_HASH")
    classification=classify(review)
    if classification["source_statuses"]!=m["source_statuses"]: raise ValueError("SOURCE_STATUS")
    ambiguous=[{"league":k[0],"name":k[1],"identities":sorted(v)} for k,v in names.items() if len(v)>1]
    return m,p,objects,rows,{"rows":len(rows),"partitions":len(objects),"bytes":total,"coverage":dict(coverage),
                            "duplicate_exact_keys":0,"ambiguous_names":ambiguous,"classification":classification}


def rehearsal(objects):
    # Constructor is hardwired to memory; cannot pass a production adapter.
    store=InMemoryObjectStore()
    def copy():
        writes=0
        for key,receipt in sorted(objects.items()):
            body=Path(receipt["path"]).read_bytes()
            if prev.sha(body)!=receipt["sha256"] or len(body)!=receipt["bytes"]: raise ValueError("COPY_INPUT_CHANGED")
            try:
                store.put_object_if_absent(key,body,content_type="application/vnd.apache.parquet",
                                           metadata={"sha256":receipt["sha256"],"row-count":str(receipt["rows"])})
                writes+=1
            except FileExistsError:
                pass
            head=store.head_object(key)
            if head is None or head.size!=len(body) or head.metadata.get("sha256")!=receipt["sha256"] or store.get_object(key)!=body:
                raise ValueError("SIMULATED_READBACK")
        return writes
    first=copy();second=copy()
    if first!=len(objects) or second!=0: raise ValueError("SIMULATED_IDEMPOTENCY")
    return store,{"simulated_creates":first,"repeat_creates":second,"real_r2_writes":0}


class IsolatedReader:
    def __init__(self,store,objects):
        if type(store) is not InMemoryObjectStore: raise ValueError("ISOLATED_STORE_REQUIRED")
        self.store=store;self.objects=objects

    def read(self,league,season):
        import pyarrow.parquet as pq
        prefix="staging/v515/season="+season+"/league="+league+"/"
        rows=[]
        for key,receipt in sorted(self.objects.items()):
            if not key.startswith(prefix): continue
            data=self.store.get_object_bounded(key,receipt["bytes"])
            if len(data)!=receipt["bytes"] or prev.sha(data)!=receipt["sha256"]: raise ValueError("READER_HASH")
            pf=pq.ParquetFile(io.BytesIO(data))
            if pf.metadata.num_rows!=receipt["rows"]: raise ValueError("READER_COUNT")
            for row in pf.read().to_pylist():
                k=archive_key(row)
                if k[:2]!=(league,season): raise ValueError("READER_SCOPE")
                # The archive discarded score/technical availability timestamps.
                # NEVER invent them or mark these observations regulation verified.
                adapted={**row,"id":str(uuid5(NAMESPACE_URL,json.dumps(k,ensure_ascii=False))),
                         "regulation":None,"reported_score":[row["home_score"],row["away_score"]],
                         "observed_at":None,"technical_observed_at":None,
                         "source_url":None}
                for field in FIELDS[1:]:
                    adapted[field]=pair([row["home_"+field],row["away_"+field]])
                for side,token in zip(("home","away"),k[3:]):
                    adapted[side+"_provider_team_id"]=token[1] if token[0]=="bzzoiro" else None
                rows.append(adapted)
        if len({r["id"] for r in rows})!=len(rows): raise ValueError("READER_DUPLICATE")
        return rows


def preview(rows,team_name,cutoff):
    # Descriptive source-reported preview ONLY. Use existing profile calculation
    # with synthetic adapter field (not verification); label output explicitly.
    # Historical evidence mode is always tested separately and fails closed.
    # Exact alias/ID selection; orient via canonical display name for both sides.
    from app.archive.team_identity import resolve_verified_team_id
    selected=[]
    for row in rows:
        if row["date"]>=cutoff.date().isoformat(): continue
        target=resolve_verified_team_id(row["league"],team_name)
        match=[]
        for side in ("home","away"):
            match.append(norm(row[side+"_team"])==norm(team_name) or
                         (target is not None and row.get(side+"_provider_team_id")==target))
        if sum(match)!=1: continue
        item={**row,"regulation":row["reported_score"]}
        item["home_team" if match[0] else "away_team"]=team_name
        selected.append(item)
    result=profile(selected,team_name,cutoff,False,20)
    strict=profile(selected,team_name,cutoff,True,20)
    if strict["coverage"]["eligible"]!=0: raise ValueError("TEMPORAL_EVIDENCE_LEAK")
    return {"label":"ISOLATED_SOURCE_REPORTED_PREVIEW_NOT_FINAL","team":team_name,
            "windows":result["windows"],"technical_windows":result["technical_windows"],
            "technical_venue_windows":result["technical_venue_windows"],
            "historical_status":strict["status"],"historical_eligible":0,
            "regulation_verified":False,"publishable":False}


def execute(manifest,plan,output):
    m,p,objects,rows,audit_report=audit(manifest,plan)
    store,transfer=rehearsal(objects)
    reader=IsolatedReader(store,objects)
    scopes=defaultdict(list)
    for part in m["partitions"]:
        lg,se=part["league"],part["season"]
        scopes[lg].extend(reader.read(lg,se))
    if sum(map(len,scopes.values()))!=len(rows): raise ValueError("READER_TOTAL")
    samples=[]
    for league,team_name in (("en.pl","Arsenal"),("es.1","FC Barcelona"),("de.bl1","FC Bayern München"),
                              ("tr.1","Galatasaray"),("pt.1","Benfica"),("nl.1","PSV Eindhoven"),("sco.1","Celtic")):
        if league not in scopes: continue
        report=preview(scopes[league],team_name,cutoff_at(prev.CUTOFF))
        samples.append({"league":league,**report})
    detail=write_isolated({"audit":audit_report,"samples":samples,"promotion":"NO_GO"},Path(output)/"reports")
    result={"status":"ISOLATED_REHEARSAL_COMPLETE","rows":len(rows),"partitions":len(objects),
            "parquet_bytes":audit_report["bytes"],"coverage":audit_report["coverage"],
            "source_statuses":audit_report["classification"]["source_statuses"],
            "row_categories":audit_report["classification"]["row_categories"],
            "ambiguous_names":len(audit_report["ambiguous_names"]),
            "prior_score_conflicts":len(audit_report["classification"]["prior_score_conflicts"]),
            "analysis_samples":[{"league":x["league"],"team":x["team"],
                "windows":{k:v["matches"] for k,v in x["windows"].items()},
                "historical_status":x["historical_status"]} for x in samples],
            "transfer":transfer,"detail":detail,"promotion":"NO_GO",
            "blockers":["SOURCE_REVIEW","UNRESOLVED_IDENTITIES","INDEPENDENT_FINAL_VERIFICATION",
                        "OBSERVATION_TIMESTAMPS_MISSING","PRODUCTION_READER_INTEGRATION_NOT_AUTHORIZED"],
            "r2_writes":0,"postgresql_writes":0}
    return {**result,"manifest":write_isolated(result,Path(output)/"manifests")}


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--rehearse",action="store_true")
    p.add_argument("--manifest",type=Path,default=MANIFEST)
    p.add_argument("--plan",type=Path,default=PLAN)
    p.add_argument("--output",type=Path,default=Path(".local/v516"))
    a=p.parse_args(argv)
    result=execute(a.manifest,a.plan,a.output) if a.rehearse else {"status":"DRY_RUN","promotion":"NO_GO"}
    print(json.dumps(result,ensure_ascii=False))
    return 0

if __name__=="__main__":
    raise SystemExit(main())
