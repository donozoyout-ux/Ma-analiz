"""Offline reparse, conservative identity audit and isolated R2 transfer plan.
No network clients or production mutations. No publication authorization.
"""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
from datetime import date
import hashlib
import io
import json
from pathlib import Path
import re
import unicodedata

from app.jobs import v514_history as txt, v512_history as prev
from app.jobs.v511_inventory import norm, pair, team
from app.jobs.dynamic_team_history import write_isolated

BASE=".local/v513/manifests/75ff642f51e4f7a96eec3de8c81e154b40680f595b6f9b33684277c68a39248e.json"
SOURCE=".local/v514/manifests/441dd8497edb7b31ef70fcdcd6841c217cb34409df3a0d451d7febd44e709ae2.json"
COMPARE=".local/v514/manifests/6cb4bc9e23b7abca21cc2fb0832954ad66419bef22d8f7808be17935fba99ec4.json"
TECH=("corners","yellow_cards","red_cards","first_half_corners")
FIELDS=("score",*TECH)


def read_receipt(receipt, root):
    import pyarrow.parquet as pq
    digest=receipt["sha256"]
    if not re.fullmatch("[0-9a-f]{64}",digest):
        raise ValueError("RECEIPT_HASH_FORMAT")
    path=Path(receipt["path"]).resolve()
    if not path.is_relative_to(Path(root).resolve()) or path.name!=digest+".parquet":
        raise ValueError("RECEIPT_PATH")
    data=path.read_bytes()
    if len(data)!=receipt["bytes"] or prev.sha(data)!=digest:
        raise ValueError("RECEIPT_HASH")
    pf=pq.ParquetFile(io.BytesIO(data))
    if pf.metadata.num_rows!=receipt["rows"] or pf.metadata.num_rows>100000:
        raise ValueError("RECEIPT_COUNT")
    return pf.read().to_pylist()


def identity(row, side, aliases):
    name=norm(row[side+"_team"])
    stored=row.get(side+"_identity")
    if stored is not None:
        token=json.loads(stored)
        if not isinstance(token,list) or len(token)!=2:
            raise ValueError("IDENTITY_SHAPE")
        if token[0]=="bzzoiro" and type(token[1]) is int and token[1]>0:
            return tuple(token)
        if token!=["name",name]:
            raise ValueError("IDENTITY_NAME_CONFLICT")
    token=team(row["league"],row,side)
    learned=aliases.get((row["league"],name),set())
    if len(learned)>1 or (token[0]=="bzzoiro" and learned and token not in learned):
        raise ValueError("ALIAS_ID_CONFLICT")
    return next(iter(learned)) if token[0]=="name" and len(learned)==1 else token


def hint(name):
    # Only for review, NEVER for automatic identity merges.
    name=unicodedata.normalize("NFKD",norm(name))
    name="".join(c for c in name if not unicodedata.combining(c))
    name=re.sub(r"\b(?:fc|cf|afc|sc|sv|fk|sk|ac|as|rc|ud|cd|kv)\b"," ",name)
    return "".join(c for c in name if c.isalnum())


def key(row,aliases):
    lg,se,day=row["league"],row["season"],row["date"]
    d=date.fromisoformat(day)
    if d>=prev.CUTOFF:
        raise ValueError("DATE_CUTOFF")
    if re.fullmatch(r"\d{4}",se):
        if int(se)!=d.year: raise ValueError("SEASON_DATE")
    elif not re.fullmatch(r"\d{4}-\d{4}",se):
        raise ValueError("SEASON_FORMAT")
    else:
        y=int(se[:4])
        if se!=f"{y}-{y+1}" or not date(y,7,1)<=d<date(y+1,7,1):
            raise ValueError("SEASON_DATE")
    a,b=identity(row,"home",aliases),identity(row,"away",aliases)
    if a==b: raise ValueError("SAME_TEAM")
    return lg,se,day,a,b


def fields(row):
    result={}
    for field in FIELDS:
        value=row.get("reported_score") if field=="score" and "reported_score" in row else [row.get("home_"+field),row.get("away_"+field)]
        p=pair(value)
        if p is None and value is not None and not (isinstance(value,list) and value==[None,None]):
            raise ValueError("INVALID_FIELD:"+field)
        result[field]=p
    if result["score"] is None: raise ValueError("SCORE_MISSING")
    return result


def reparse(source,root,output):
    manifest=txt.checked_json(source)
    catalog={(e["repo"],e["path"]):e for e in txt.CATALOG}
    if len(manifest["partitions"])!=len(catalog): raise ValueError("SOURCE_CATALOG_COUNT")
    seen=set();rows=[];issues=[];reports=[]
    for part in manifest["partitions"]:
        k=(part["repo"],part["path"]);entry=catalog[k]
        if k in seen or any(part.get(f)!=v for f,v in entry.items()):
            raise ValueError("SOURCE_CATALOG_SCOPE")
        seen.add(k)
        old=read_receipt(part["parquet"],root) if part.get("parquet") else []
        if len(old)!=part.get("matches",0): raise ValueError("OLD_PARTITION_COUNT")
        raw=(Path(root)/"raw"/(entry["blob"]+".txt")).read_bytes()
        try:
            parsed,rejected,future=txt.parse(entry,raw)
        except (ValueError,UnicodeError) as exc:
            reports.append({"path":entry["path"],"status":"BLOCKED","reason":str(exc)})
            continue
        issues.extend({"repo":entry["repo"],"path":entry["path"],**x} for x in rejected)
        reports.append({"path":entry["path"],"status":"PARTIAL" if rejected else "PARSED",
                        "old_rows":len(old),"new_rows":len(parsed),"rejected":len(rejected),"future":future})
        rows.extend(parsed)
    return rows,reports,issues


def reconcile(base_rows,new_rows,prior_issues):
    aliases=defaultdict(set)
    for row in base_rows:
        for side in ("home","away"):
            token=json.loads(row[side+"_identity"])
            if token[0]=="bzzoiro":
                aliases[(row["league"],norm(row[side+"_team"]))].add(tuple(token))
    groups=defaultdict(list); review=[];counts=Counter()
    blocked=set()
    for issue in prior_issues:
        k=issue["key"]
        blocked.add((*k[:3],tuple(k[3]),tuple(k[4])))
    for kind,rows in (("base",base_rows),("txt",new_rows)):
        for row in rows:
            try:
                k=key(row,aliases);value=fields(row)
            except (ValueError,KeyError,TypeError) as exc:
                review.append({"reason":"ROW_IDENTITY_OR_VALUE","source":kind,"detail":str(exc),"row":row})
                counts["invalid_rows"]+=1;continue
            groups[k].append((kind,row,value))
    # Conservative alias-collision screen by date, league, ordered teams.
    # Do not collapse uncertain aliases; quarantine TXT-only keys with a
    # plausible same-day base match. Retain the established base record.
    hints=defaultdict(set);base_keys=set()
    for k,items in groups.items():
        if any(x[0]=="base" for x in items): base_keys.add(k)
        for _,row,_ in items:
            hints[(*k[:3],hint(row["home_team"]),hint(row["away_team"]))].add(k)
    suspicious=set()
    for keys in hints.values():
        if len(keys)>1:
            suspicious.update(keys-base_keys)
            if not keys&base_keys: suspicious.update(keys)
    clean=[];scopes=defaultdict(Counter)
    for k,items in sorted(groups.items()):
        lg,se,day,home,away=k;scope=scopes[(lg,se)]
        counts["duplicate_rows"]+=len(items)-1
        if k in blocked or k in suspicious:
            counts["held_identity_or_prior_conflict"]+=1
            review.append({"key":k,"reason":"PRIOR_CONFLICT" if k in blocked else "POSSIBLE_ALIAS_DUPLICATE",
                           "sources":[x[1] for x in items]});continue
        values={f:{x[2][f] for x in items if x[2][f] is not None} for f in FIELDS}
        conflicts={f:sorted(v) for f,v in values.items() if len(v)>1}
        if conflicts:
            counts["score_conflicts"]+=int("score" in conflicts)
            counts["technical_conflicts"]+=int(any(f in TECH for f in conflicts))
            review.append({"key":k,"reason":"VALUE_CONFLICT","conflicts":conflicts,
                           "sources":[x[1] for x in items]});continue
        primary=next((x[1] for x in items if x[0]=="base"),items[0][1])
        sources=set();receipts=set()
        for kind,row,_ in items:
            if kind=="base":
                sources.update(row["sources"]);receipts.update(row["receipts"])
            else:
                sources.add("openfootball_txt")
                receipts.add(row["source_url"]+"#L"+str(row["source_line"])+"@"+row["source_blob"])
        result={"league":lg,"season":se,"date":day,"home_team":primary["home_team"],"away_team":primary["away_team"],
                "home_identity":json.dumps(home),"away_identity":json.dumps(away),"sources":sorted(sources),
                "receipts":sorted(receipts),"independent_final_verified":False,"regulation_verified":False,
                "promotion":"NO_GO"}
        for f,v in values.items():
            p=next(iter(v),None)
            result["home_"+f]=p[0] if p else None
            result["away_"+f]=p[1] if p else None
            if f in TECH:
                counts["missing_"+f]+=int(p is None);scope["missing_"+f]+=int(p is None)
        clean.append(result);counts["accepted"]+=1;scope["accepted"]+=1
        counts["txt_only_accepted"]+=int(k not in base_keys)
    return clean,review,dict(counts),[{"league":l,"season":s,**v} for (l,s),v in sorted(scopes.items())]


def execute(base,source,comparison,output):
    base=Path(base);source=Path(source);output=Path(output)
    b=txt.checked_json(base);c=txt.checked_json(comparison)
    if b["status"]!="ISOLATED_RECONCILIATION_COMPLETE" or c["status"]!="CANDIDATE_COMPARISON":
        raise ValueError("INPUT_SCOPE")
    oldroot=base.parent.parent;txtroot=source.parent.parent
    old=[]
    for part in b["partitions"]:
        rows=read_receipt(part["parquet"],oldroot)
        if any((r["league"],r["season"])!=(part["league"],part["season"]) for r in rows):
            raise ValueError("BASE_PARTITION_SCOPE")
        old.extend(rows)
    if len(old)!=33689 or len(read_receipt(c["candidate_parquet"],txtroot))!=29590:
        raise ValueError("INPUT_COUNTS")
    prior=txt.checked_json(Path(b["quarantine"]["path"]))["issues"]
    new,reports,parse_issues=reparse(source,txtroot,output)
    rows,issues,counts,scopes=reconcile(old,new,prior)
    partitions=defaultdict(list)
    for row in rows: partitions[(row["league"],row["season"])].append(row)
    receipts=[]
    for (lg,se),part in sorted(partitions.items()):
        receipt=prev.parquet(part,output/"partitions")
        receipts.append({"league":lg,"season":se,"parquet":receipt})
    total=sum(x["parquet"]["bytes"] for x in receipts)
    if sum(x["parquet"]["rows"] for x in receipts)!=len(rows): raise ValueError("OUTPUT_COUNT")
    review=write_isolated({"issues":issues,"prior_issues":prior,"parse_issues":parse_issues,"source_reports":reports,"promotion":"NO_GO"},output/"review")
    manifest={"status":"ISOLATED_ARCHIVE_READY_FOR_REVIEW","previous_candidate_upper":63279,
              "base_rows":len(old),"reparsed_source_rows":len(new),"counts":counts,"scopes":scopes,
              "source_statuses":dict(Counter(x["status"] for x in reports)),
              "prior_score_conflicts":sum("score" in x["conflicts"] for x in prior),
              "partitions":receipts,"parquet_bytes":total,"review":review,
              "input_manifests":{"base":base.stem,"source":source.stem,"comparison":Path(comparison).stem},
              "promotion":"NO_GO","r2_writes":0,"postgresql_writes":0}
    m=write_isolated(manifest,output/"manifests")
    # Proposed namespace only. No actual storage client, no overwrite/delete.
    plan={"status":"DRY_RUN_ONLY","archive_sha256":m["sha256"],"objects":[
          {"proposed_key":"staging/v515/season="+x["season"]+"/league="+x["league"]+"/"+x["parquet"]["sha256"]+".parquet",
           **x["parquet"]} for x in receipts],
          "parquet_bytes":total,"last_observed_bucket_bytes":b["r2_scan"]["bucket_listed_bytes"],
          "estimated_bytes_after_parquet_only":b["r2_scan"]["bucket_listed_bytes"]+total,
          "required_before_any_write":["explicit operator approval","fresh read-only R2 inventory and quota check","source licence and provenance review",
           "independent score/identity review","validate reader compatibility in isolation","immutable conditional create and SHA-256 readback"],
          "overwrite":False,"delete":False,"promotion":"NO_GO","r2_writes":0,"postgresql_writes":0}
    return {**manifest,"manifest":m,"transfer_plan":write_isolated(plan,output/"plans")}


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--build",action="store_true")
    p.add_argument("--base",default=BASE)
    p.add_argument("--source",default=SOURCE)
    p.add_argument("--comparison",default=COMPARE)
    p.add_argument("--output",type=Path,default=Path(".local/v515"))
    a=p.parse_args(argv)
    result=execute(a.base,a.source,a.comparison,a.output) if a.build else {"status":"DRY_RUN","promotion":"NO_GO"}
    print(json.dumps({k:v for k,v in result.items() if k not in {"partitions","scopes"}},ensure_ascii=False))
    return 0

if __name__=="__main__":
    raise SystemExit(main())
