"""V5.13 local reconciliation of verified-byte inputs and read-only R2 observations.
No publication, no SQL. Scores are observations, not certified normal-time finals.
"""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
from datetime import date
import io
import json
from pathlib import Path

from app.jobs import v512_history as previous
from app.jobs.v511_inventory import inventory, observation, norm, pair, FIELDS
from app.jobs.dynamic_team_history import write_isolated

TECH = (*FIELDS[1:], "first_half_corners")
ALL_FIELDS = ("score", *TECH)


def verified_manifest(root, status, expected_count, explicit=None):
    root=Path(root)
    paths=[Path(explicit)] if explicit else sorted((root/"manifests").glob("*.json"))
    found=[]
    for path in paths:
        data=path.read_bytes()
        obj=json.loads(data)
        if obj.get("status")!=status:
            continue
        if previous.sha(data)!=path.stem or obj.get("promotion")!="NO_GO":
            raise ValueError("MANIFEST_HASH_OR_SCOPE")
        field="score_observations" if status=="LOCAL_COLLECTION_COMPLETE" else "matches"
        if obj.get(field)==expected_count:
            found.append((path,obj))
    if not found:
        raise ValueError("COMPLETE_MANIFEST_REQUIRED:"+status)
    # Multiple resume manifests may differ only in request counters. Require
    # identical partition receipts before choosing deterministically.
    if any(obj["partitions"]!=found[0][1]["partitions"] for _,obj in found):
        raise ValueError("AMBIGUOUS_MANIFEST: supply explicit manifest")
    return found[0]


def read_parquet(root, provider, receipt):
    import pyarrow.parquet as pq
    digest=receipt["sha256"]
    if len(digest)!=64 or any(c not in "0123456789abcdef" for c in digest):
        raise ValueError("PARQUET_RECEIPT")
    path=Path(root)/provider/"partitions"/(digest+".parquet")
    data=path.read_bytes()
    if len(data)!=receipt["bytes"] or previous.sha(data)!=digest:
        raise ValueError("PARQUET_HASH")
    pf=pq.ParquetFile(io.BytesIO(data))
    if pf.metadata.num_rows!=receipt["rows"] or pf.metadata.num_rows>50000:
        raise ValueError("PARQUET_COUNT")
    return pf.read().to_pylist()


def local_inputs(root, v510, open_manifest=None, bzz_manifest=None):
    opath,om=verified_manifest(root,"LOCAL_COLLECTION_COMPLETE",31191,open_manifest)
    bpath,bm=verified_manifest(root,"LOCAL_PARQUET_VERIFIED",2077,bzz_manifest)
    if om.get("cutoff")!=previous.CUTOFF.isoformat() or len(om["partitions"])!=len(previous.CATALOG):
        raise ValueError("OPENFOOTBALL_SCOPE")
    seen=set(); inputs=[]
    for part in om["partitions"]:
        path=part["source_path"]
        if path in seen or path not in previous.CATALOG or part.get("status")!="LOCAL_SCORE_OBSERVATIONS":
            raise ValueError("OPENFOOTBALL_PARTITION")
        seen.add(path)
        blob=previous.CATALOG[path]
        raw=(Path(root)/"openfootball"/"raw"/(blob+".json")).read_bytes()
        parsed=previous.parse_source(path,raw,previous.CUTOFF)
        rows=parsed.pop("rows")
        if any(part.get(k)!=v for k,v in parsed.items()) or part["matches"]!=len(rows):
            raise ValueError("OPENFOOTBALL_SOURCE_READBACK")
        receipt=part["parquet"]
        if rows and read_parquet(root,"openfootball",receipt)!=rows:
            raise ValueError("OPENFOOTBALL_PARQUET_READBACK")
        if not rows and receipt is not None:
            raise ValueError("EMPTY_PARTITION_RECEIPT")
        for row in rows:
            inputs.append(("openfootball",row,row["league"],row["season"],receipt["sha256"]))
    if seen!=set(previous.CATALOG) or len(inputs)!=31191:
        raise ValueError("OPENFOOTBALL_TOTAL")
    original=previous.validate_partitions(v510)
    expected={(obj["league"],obj["season"]):(obj,rows,digest) for obj,rows,digest in original}
    seen=set()
    for part in bm["partitions"]:
        key=(part["league"],part["season"])
        if key in seen or key not in expected:
            raise ValueError("BZZOIRO_PARTITION")
        seen.add(key)
        obj,rows,digest=expected[key]
        if part["input_sha256"]!=digest or part["coverage"]!=obj["coverage"] or part["license_review"]!=obj["license_review"]:
            raise ValueError("BZZOIRO_RECEIPT")
        receipt=part["parquet"]
        if read_parquet(root,"bzzoiro",receipt)!=rows:
            raise ValueError("BZZOIRO_PARQUET_READBACK")
        for row in rows:
            inputs.append(("bzzoiro",row,row["canonical_league"],row["canonical_season"],receipt["sha256"]))
    if seen!=set(expected) or len(inputs)!=33268:
        raise ValueError("BZZOIRO_TOTAL")
    return inputs, {"openfootball_manifest":opath.stem,"bzzoiro_manifest":bpath.stem}


class Reconciler:
    def __init__(self):
        self.items=[]
        self.aliases=defaultdict(set)

    def add(self,key,values,identity,row,source,receipt,fixture=True):
        league,season,day,home,away=key
        # Learn exact name -> provider ID only from explicit Bzzoiro rows.
        # Never learn fuzzy aliases or join across league/season boundaries.
        if row.get("provider")=="bzzoiro":
            for side,token in (("home",home),("away",away)):
                if token[0]=="bzzoiro":
                    self.aliases[(league,norm(row[side+"_team"]))].add(token)
        values=dict(values)
        if source!="r2:statistics":
            values["first_half_corners"]=pair(row.get("first_half_corners")) or pair([row.get("first_half_home_corners"),row.get("first_half_away_corners")])
        self.items.append((key,values,identity,source,receipt,fixture,row["home_team"],row["away_team"]))

    def local(self, source,row,league,season,digest):
        key,values,identity=observation(row,league,season,"bzzoiro" if source=="bzzoiro" else "season-bulk")
        self.add(key,values,identity,row,source,digest)

    def r2(self,key,values,identity,row,object_key,index,sha256):
        prefix=object_key.split("/")[0]
        self.add(key,values,identity,row,"r2:"+prefix,
                 object_key+"#"+str(index)+"@"+sha256,
                 prefix in {"matches","source_matches","season-bulk","bzzoiro"})

    def finish(self):
        groups=defaultdict(list); provider_keys=defaultdict(set); ambiguous=set()
        for key,values,identity,source,receipt,fixture,home,away in self.items:
            tokens=[]
            for token,display in zip(key[3:],(home,away)):
                candidates=self.aliases.get((key[0],norm(display)),set())
                if len(candidates)>1:
                    ambiguous.add(key)
                if token[0]=="name" and len(candidates)==1:
                    token=next(iter(candidates))
                elif token[0]=="bzzoiro" and candidates and token not in candidates:
                    ambiguous.add(key)
                tokens.append(token)
            newkey=(*key[:3],*tokens)
            if key in ambiguous or tokens[0]==tokens[1]:
                ambiguous.add(newkey)
            groups[newkey].append((values,identity,source,receipt,fixture,home,away))
            if identity:
                provider_keys[identity].add(newkey)
        for keys in provider_keys.values():
            if len(keys)>1:
                ambiguous.update(keys)
        # Different dates for same ordered pair in different sources are
        # possible reschedules or playoff repeats: report, never auto-merge.
        by_pair=defaultdict(list)
        for key in groups:
            by_pair[(*key[:2],*key[3:])].append(key)
        date_review=[]
        for keys in by_pair.values():
            if len(keys)<2: continue
            for key in keys:
                sources={x[2].split(":")[0] for x in groups[key]}
                if len(sources)>1: continue
                if any(sources.isdisjoint({x[2].split(":")[0] for x in groups[other]})
                       for other in keys if other!=key):
                    date_review.append(key)
        # Date-review candidates are held, not counted as certain net new.
        ambiguous.update(date_review)
        clean=[]; issues=[]; counts=Counter(); scopes=defaultdict(Counter)
        for key,items in sorted(groups.items()):
            league,season,day,home,away=key
            scope=scopes[(league,season)]
            scope["candidates"]+=1
            values=defaultdict(set); ids=defaultdict(set)
            sources=sorted({x[2] for x in items})
            fixture_count=sum(x[4] for x in items)
            for fields,identity,*_ in items:
                if identity: ids[identity[0]].add(identity[1])
                for field,value in fields.items():
                    if value is not None: values[field].add(value)
            conflicts=[f for f in ALL_FIELDS if len(values[f])>1]
            identity_conflict=key in ambiguous or any(len(v)>1 for v in ids.values())
            if fixture_count>1:
                counts["duplicate_fixture_groups"]+=1
                counts["duplicate_fixture_rows"]+=fixture_count-1
            if any(s.startswith("r2:") for s in sources):
                counts["existing_r2_candidates"]+=1
                if any(not s.startswith("r2:") for s in sources):
                    counts["local_r2_overlap"]+=1
            else:
                counts["local_only_candidates"]+=1
            if conflicts or identity_conflict:
                counts["quarantined"]+=1
                counts["score_conflicts"]+=int("score" in conflicts)
                counts["identity_or_date_conflicts"]+=int(identity_conflict)
                counts["technical_conflicts"]+=int(any(f in TECH for f in conflicts))
                scope["quarantined"]+=1
                issues.append({"key":key,"identity_or_date_conflict":identity_conflict,
                               "conflicts":{f:sorted(values[f]) for f in conflicts},
                               "sources":sources,"receipts":sorted({x[3] for x in items})})
                continue
            if not fixture_count or not values["score"]:
                counts["without_score_or_fixture"]+=1
                scope["without_score_or_fixture"]+=1
                continue
            scope["accepted"]+=1
            counts["accepted"]+=1
            is_new=not any(s.startswith("r2:") for s in sources)
            counts["accepted_local_only"]+=int(is_new)
            # Preserve provenance and unknowns. No source score is upgraded
            # to independently verified or regulation verified.
            record={"league":league,"season":season,"date":day,
                    "home_team":items[0][5],"away_team":items[0][6],
                    "home_identity":json.dumps(home),"away_identity":json.dumps(away),
                    "sources":sources,"receipts":sorted({x[3] for x in items}),
                    "candidate_new_to_r2":is_new,"independent_final_verified":False,
                    "regulation_verified":False,"promotion":"NO_GO"}
            for field in ALL_FIELDS:
                value=next(iter(values[field]),None)
                record["home_"+field]=value[0] if value is not None else None
                record["away_"+field]=value[1] if value is not None else None
                if field in TECH:
                    counts["missing_"+field]+=int(value is None)
                    scope["missing_"+field]+=int(value is None)
            clean.append(record)
        return clean,issues,dict(counts),[{"league":l,"season":s,**v} for (l,s),v in sorted(scopes.items())]


def run(root,v510,output,store=None,open_manifest=None,bzz_manifest=None):
    inputs,manifests=local_inputs(root,v510,open_manifest,bzz_manifest)
    merger=Reconciler()
    for item in inputs:
        merger.local(*item)
    r2=inventory(store,max_reads=20000,on_observation=merger.r2) if store is not None else None
    if r2 is not None and r2["status"]!="LISTED_AND_SCANNED":
        raise ValueError("R2_SCAN_INCOMPLETE")
    rows,issues,counts,scopes=merger.finish()
    # Uniform schema even where an entire partition has no technical values.
    partitions=defaultdict(list)
    for row in rows:
        partitions[(row["league"],row["season"])].append(row)
    receipts=[]
    for (league,season),part in sorted(partitions.items()):
        receipts.append({"league":league,"season":season,
                         "parquet":previous.parquet(part,Path(output)/"partitions")})
    issue_receipt=write_isolated({"issues":issues,"promotion":"NO_GO"},Path(output)/"quarantine")
    report={"status":"ISOLATED_RECONCILIATION_COMPLETE" if store is not None else "LOCAL_ONLY_RECONCILIATION",
            "input_records":len(inputs),"source_manifests":manifests,"counts":counts,"scopes":scopes,
            "parquet_bytes":sum(x["parquet"]["bytes"] for x in receipts),"partitions":receipts,
            "quarantine":issue_receipt,"r2_scan":None if r2 is None else {k:r2[k] for k in ("status","objects","read_objects","bucket_listed_bytes")},
            "target":50000,"promotion":"NO_GO","r2_writes":0,"postgresql_writes":0,
            "note":"Candidate reconciliation only; exact/reviewed names, no fuzzy merge; date ambiguity held; R2 manifests not independently verified; local-only candidates not certified net-new."}
    return {**report,"manifest":write_isolated(report,Path(output)/"manifests")}


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--reconcile",action="store_true")
    p.add_argument("--allow-r2-read",action="store_true")
    p.add_argument("--input",type=Path,default=Path(".local/v512"))
    p.add_argument("--v510",type=Path,default=Path(".local/v510-archive/partitions"))
    p.add_argument("--output",type=Path,default=Path(".local/v513"))
    p.add_argument("--open-manifest",type=Path)
    p.add_argument("--bzz-manifest",type=Path)
    a=p.parse_args(argv)
    if not a.reconcile:
        print(json.dumps({"status":"DRY_RUN","target":50000,"promotion":"NO_GO","r2_writes":0,"postgresql_writes":0}))
        return 0
    store=None
    try:
        if a.allow_r2_read:
            from app.storage.r2 import R2ObjectStore
            store=R2ObjectStore()
        result=run(a.input,a.v510,a.output,store,a.open_manifest,a.bzz_manifest)
        print(json.dumps({k:v for k,v in result.items() if k not in {"partitions","scopes"}},ensure_ascii=False))
    finally:
        if store is not None: store.client.close()
    return 0


if __name__=="__main__":
    raise SystemExit(main())
