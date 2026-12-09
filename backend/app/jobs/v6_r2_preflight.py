"""V6 read-only transfer preflight. No real write path, no SQL, no deploy."""
import argparse,json,hashlib
from pathlib import Path
from collections import Counter,defaultdict
from app.jobs import v6_preview as preview,v516_readiness as ready,v515_archive as stage,v514_history as txt
from app.jobs.v511_inventory import inventory,norm,pair
from app.jobs.dynamic_team_history import write_isolated
from app.jobs.v6_prediction_ledger import report as ledger_report

PLAN=preview.ROOT/"plans/c78fe380f857e5d3199e766bdb8d7adb9d6eb6323f1681d4d311b5aee6dbba43.json"
LICENSES={"openfootball":"CC0-1.0","openfootball_txt":"CC0-1.0","bzzoiro":"BSD-4.0-private-internal-only"}
def license_status(row):
    sources=set(row["sources"])
    # R2 prefix is a storage location, not proof of upstream license.
    if not sources or sources-set(LICENSES):return "SOURCE_LINEAGE_REVIEW"
    if "bzzoiro" in sources:return "PRIVATE_STORAGE_RIGHTS_REVIEW"
    return "CC0_CANDIDATE_REVIEW"

def audit(manifest,plan):
    m,rows,_=preview.read_archive(manifest)
    p=txt.checked_json(plan)
    if p["status"]!="PROPOSED_ONLY" or p["archive_sha256"]!=Path(manifest).stem or p["overwrite"] is not False or p["delete"] is not False:raise ValueError("PLAN_SCOPE")
    objects={}
    for part in m["partitions"]:
        rec=part["parquet"];key="staging/v6/season="+part["season"]+"/league="+part["league"]+"/"+rec["sha256"]+".parquet"
        if key in objects:raise ValueError("DUPLICATE_OBJECT")
        objects[key]=rec
    actual={x["proposed_key"]:{k:v for k,v in x.items() if k!="proposed_key"} for x in p["objects"]}
    if len(actual)!=len(p["objects"]) or actual!=objects:raise ValueError("PLAN_OBJECT_MISMATCH")
    if sum(v["bytes"] for v in objects.values())!=m["parquet_bytes"]:raise ValueError("BYTE_COUNT")
    return m,rows,objects

def compare(rows,observations):
    exact=defaultdict(lambda:defaultdict(set));names=defaultdict(set);pairs=defaultdict(set);ids=defaultdict(set)
    for key,values,identity,row in observations:
        for field,v in values.items():
            if v is not None:exact[key][field].add(v)
        names[(*key[:3],norm(row["home_team"]),norm(row["away_team"]))].add(key)
        pairs[(*key[:2],*key[3:])].add(key)
        if identity:ids[identity].add(key)
    conflicted=set()
    for ks in ids.values():
        if len(ks)>1:conflicted.update(ks)
    counts=Counter();issues=[];source_counts=Counter();matrix=Counter()
    for row in rows:
        k=ready.archive_key(row);lic=license_status(row)
        source_counts.update(row["sources"])
        alias=names.get((*k[:3],norm(row["home_team"]),norm(row["away_team"])),set())
        reverse=(*k[:3],k[4],k[3])
        if k in conflicted or (alias-{k}) or reverse in exact:
            status="IDENTITY_REVIEW"
        elif k in exact:
            conflict=False;enrichment=False
            for field in ready.FIELDS:
                v=pair([row.get("home_"+field),row.get("away_"+field)])
                old=exact[k].get(field,set())
                if len(old)>1 or (v is not None and old and v not in old):conflict=True
                if v is not None and not old:enrichment=True
            status="VALUE_CONFLICT" if conflict else "EXISTING_ENRICHMENT" if enrichment else "EXISTING_NO_NEW_FIELDS"
        elif pairs.get((*k[:2],*k[3:])):status="POSSIBLE_DATE_DUPLICATE"
        else:status="NET_NEW_CANDIDATE"
        counts[status]+=1;matrix[(status,lic)]+=1
        if status in {"IDENTITY_REVIEW","VALUE_CONFLICT","POSSIBLE_DATE_DUPLICATE"}:
            issues.append({"key":k,"status":status})
    return {"counts":dict(counts),"source_counts":dict(source_counts),"license_matrix":[{"status":a,"license":b,"rows":n} for (a,b),n in sorted(matrix.items())],"issues":issues}

class ReadOnly:
    def __init__(self,store):self._store=store
    def list_objects(self,prefix=""):return self._store.list_objects(prefix)
    def get_object_bounded(self,key,limit):return self._store.get_object_bounded(key,limit)

def run(manifest,plan,output,store=None):
    m,rows,objects=audit(manifest,plan)
    _,rehearsal=ready.rehearsal(objects)
    observations=[];scan=None;comparison=None
    if store is not None:
        def collect(key,values,identity,row,obj,index,sha256):
            observations.append((key,values,identity,row))
        scan=inventory(ReadOnly(store),max_reads=20000,max_bytes=128_000_000,on_observation=collect)
        comparison=compare(rows,observations)
    blockers=list(m["blockers"])+["PRIVATE_BUCKET_ACCESS_UNVERIFIED","ROW_LEVEL_SOURCE_RIGHTS_REVIEW","NON_PARQUET_MATCH_DATA_NOT_SCANNED","READER_DEDUPLICATION_NOT_VERIFIED"]
    if scan is None or scan["status"]!="LISTED_AND_SCANNED":blockers.append("FRESH_R2_SCAN_REQUIRED")
    if comparison and comparison["issues"]:blockers.append("R2_OVERLAP_REVIEW")
    result={"status":"PREFLIGHT_REVIEW_ONLY","promotion":"NO_GO","archive_sha256":Path(manifest).stem,"plan_sha256":Path(plan).stem,
            "rows":len(rows),"partitions":len(objects),"bytes":m["parquet_bytes"],"coverage":m["coverage"],
            "rehearsal":rehearsal,"ledger":ledger_report(),"r2_scan":scan,"comparison":comparison,
            "license_review":{"openfootball":"https://github.com/openfootball/football.json/blob/master/LICENSE.md","openligadb":"https://www.openligadb.de/en/license","bzzoiro":"https://sports.bzzoiro.com/docs/api-license/","goaloo":"UNVERIFIED"},
            "blockers":sorted(set(blockers)),"r2_writes":0,"postgresql_writes":0,"render_operations":0}
    receipt=write_isolated(result,Path(output)/"reports")
    print(json.dumps({**{k:v for k,v in result.items() if k not in {"r2_scan","comparison"}},"r2_scan":None if scan is None else {k:scan[k] for k in ("status","objects","read_objects","bucket_listed_bytes","object_formats","skipped_parquet")},"comparison":None if comparison is None else {k:v for k,v in comparison.items() if k!="issues"},"report":receipt},ensure_ascii=False))
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--manifest",type=Path,default=preview.MANIFEST);p.add_argument("--plan",type=Path,default=PLAN)
    p.add_argument("--output",type=Path,default=preview.ROOT/"r2-preflight")
    p.add_argument("--allow-r2-read",action="store_true")
    a=p.parse_args();store=None
    if a.allow_r2_read:
        from app.storage.r2 import R2ObjectStore
        store=R2ObjectStore()
    try:run(a.manifest,a.plan,a.output,store)
    finally:
        if store is not None:store.client.close()
if __name__=="__main__":main()
