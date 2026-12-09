"""Pinned CC0 Football.TXT discovery and local-only score observations."""
import argparse
from collections import defaultdict, Counter
from datetime import date
import io
import json
from pathlib import Path
import re

from app.jobs import v512_history as prev
from app.jobs.dynamic_team_history import write_isolated
from app.jobs.v511_inventory import norm, pair, team

CATALOG=json.loads(Path(__file__).with_name("v514_catalog.json").read_text(encoding="utf-8"))
CUTOFF=prev.CUTOFF
MONTHS={m:i for i,m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(),1)}
DATE=re.compile(r"^(Mon|Tue|Wed|Thu|Fri|Sat|Sun) ([A-Z][a-z]{2}) (\d{1,2})(?: (\d{4}))?$")
SCORE=r"(\d{1,2})-(\d{1,2})"
VERSUS=re.compile(r"^(.+?)\s+v\s+(.+?)\s+"+SCORE+r"(?:\s+\(\d{1,2}-\d{1,2}\))?$")
MIDDLE=re.compile(r"^(.+?)\s{2,}"+SCORE+r"(?:\s+\(\d{1,2}-\d{1,2}\))?\s{2,}(.+?)$")
COUNTRY=re.compile(r"\s+\([A-Z]{3}\)$")


def parse(entry,data):
    if prev.git_blob(data)!=entry["blob"]:
        raise ValueError("SOURCE_BLOB_MISMATCH")
    lines=data.decode("utf-8-sig").splitlines()
    season=entry["season"];year=int(season[:4])
    calendar=len(season)==4
    header=next((x.strip() for x in lines if x.strip()),"")
    label=season.replace("-","/")
    if not header.startswith("=") or not re.search(r"(?<!\d)"+re.escape(label)+r"(?!\d)",header):
        raise ValueError("SOURCE_HEADER_SEASON_CONFLICT")
    start=date(year,1 if calendar else 7,1)
    end=date(year+1,1 if calendar else 7,1)
    day=None;rows={};rejected=[];future=0
    for number,line in enumerate(lines,1):
        s=line.strip()
        if not s or s.startswith(("#","=","▪","»","//")):
            if s.startswith(("▪","»","=")):
                day=None
            continue
        d=DATE.fullmatch(s)
        if d:
            try:
                month=MONTHS[d[2]]
                y=int(d[4]) if d[4] else year+(not calendar and month<7)
                day=date(y,month,int(d[3]))
                if day.strftime("%a")!=d[1]:
                    day=None
            except (KeyError,ValueError):
                day=None
            continue
        # Unknown date headings invalidate the inherited date.
        if re.match(r"^(Mon|Tue|Wed|Thu|Fri|Sat|Sun)\b",s):
            day=None
        s=re.sub(r"^\d{1,2}:\d{2}\s+","",s)
        # Never interpret penalty, extra-time, awarded or scorer annotation as a team.
        if re.search(r"\bpen\.|a\.e\.t\.|\b(?:awarded|abandoned|cancelled|postponed)\b",s,re.I):
            rejected.append({"line":number,"reason":"SPECIAL_RESULT_REVIEW","text":s[:300]});continue
        if s.startswith("(") or re.search(r"\d[\u2032\u2019\x27]",s):
            continue
        a=VERSUS.fullmatch(s);b=None if " v " in s else MIDDLE.fullmatch(s)
        if a:
            home,away,h,g=a.groups()
        elif b:
            home,h,g,away=b.groups()
        else:
            if re.fullmatch(r".+?\s+v\s+.+?",s) and not re.search(r"\d+-\d+|\d+:\d+",s):
                if day is not None and day>=CUTOFF:
                    future+=1
                else:
                    rejected.append({"line":number,"reason":"UNSCORED_FIXTURE","text":s[:300]})
                continue
            if re.search(r"\bv\b|\d+-\d+|\d+:\d+",s):
                rejected.append({"line":number,"reason":"UNSUPPORTED_OR_UNPLAYED_ROW","text":s[:300]})
            continue
        if day is None or not start<=day<end:
            rejected.append({"line":number,"reason":"DATE_UNVERIFIED","text":s[:300]});continue
        if day>=CUTOFF:
            future+=1;continue
        # Do not erase country qualifiers: preserve actual source name in provenance.
        home=home.strip();away=away.strip()
        if entry["league"].startswith("uefa."):
            home=COUNTRY.sub("",home);away=COUNTRY.sub("",away)
        if re.search(r"\d+-\d+|\b(?:pen\.|a\.e\.t\.)|[\[\]]",home+" "+away) or norm(home)==norm(away):
            rejected.append({"line":number,"reason":"SAME_TEAM"});continue
        key=(entry["league"],season,day.isoformat(),norm(home),norm(away))
        score=[int(h),int(g)]
        row={"league":entry["league"],"season":str(year) if calendar else f"{year}-{year+1}",
             "date":day.isoformat(),"home_team":home,"away_team":away,"reported_score":score,
             "source":"openfootball_txt","source_url":url(entry),"source_blob":entry["blob"],
             "source_line":number,"source_licence":"CC0-1.0","qualifier":entry["qualifier"],
             "final_confirmed":False,"regulation_verified":False}
        if key in rows and rows[key]["reported_score"]!=score:
            raise ValueError("SOURCE_SCORE_CONFLICT")
        rows.setdefault(key,row)
    return list(rows.values()),rejected,future


def url(entry):
    return "https://raw.githubusercontent.com/openfootball/"+entry["repo"]+"/"+entry["revision"]+"/"+entry["path"]


def plan():
    return {"status":"DRY_RUN","target":50000,"previous_candidates":33689,"remaining_candidate_target":16311,
            "source_files":len(CATALOG),"by_repo":dict(Counter(x["repo"] for x in CATALOG)),
            "source_requests":0,"promotion":"NO_GO"}


def collect(output,max_files,fetch=None):
    import httpx
    if not 1<=max_files<=len(CATALOG):
        raise ValueError("REQUEST_LIMIT")
    output=Path(output);reports=[];requests=0;rejects=[]
    def download(entry):
        with httpx.stream("GET",url(entry),follow_redirects=False,timeout=30) as response:
            response.raise_for_status()
            data=bytearray()
            for chunk in response.iter_bytes():
                if len(data)+len(chunk)>4_000_000:
                    raise ValueError("SOURCE_SIZE")
                data.extend(chunk)
        return bytes(data)
    for entry in CATALOG:
        cache=output/"raw"/(entry["blob"]+".txt")
        try:
            if cache.exists():
                data=cache.read_bytes()
            elif requests<max_files:
                requests+=1;data=(fetch or download)(entry)
                if len(data)>4_000_000 or prev.git_blob(data)!=entry["blob"]:
                    raise ValueError("SOURCE_INTEGRITY")
                prev.immutable(cache,data)
            else:
                reports.append({**entry,"status":"PENDING"});continue
            rows,bad,future=parse(entry,data)
            receipt=prev.parquet(rows,output/"partitions") if rows else None
            rejects.extend({"source":url(entry),**x} for x in bad)
            reports.append({**entry,"status":"PARTIAL_PARSE" if bad else "PARSED",
                            "matches":len(rows),"rejected":len(bad),"future":future,"parquet":receipt})
        except (ValueError,KeyError,TypeError,OSError,httpx.HTTPError) as exc:
            reports.append({**entry,"status":"BLOCKED","reason":str(exc) if type(exc) is ValueError else type(exc).__name__})
    result={"status":"LOCAL_SOURCE_SCAN_COMPLETE" if all(x["status"]=="PARSED" for x in reports) else "PARTIAL",
            "source_requests":requests,"score_observations":sum(x.get("matches",0) for x in reports),
            "source_files":len(CATALOG),"statuses":dict(Counter(x["status"] for x in reports)),
            "partitions":reports,"rejected_rows":write_isolated({"rows":rejects,"promotion":"NO_GO"},output/"review"),
            "promotion":"NO_GO","r2_writes":0,"postgresql_writes":0,
            "note":"Parsed observations only; missing and unsupported rows reported, not counted as new matches."}
    return {**result,"manifest":write_isolated(result,output/"manifests")}


def checked_json(path):
    path=Path(path);data=path.read_bytes()
    if prev.sha(data)!=path.stem:
        raise ValueError("MANIFEST_HASH")
    obj=json.loads(data)
    if obj.get("promotion")!="NO_GO":
        raise ValueError("MANIFEST_SCOPE")
    return obj


def conflict_review(quarantine,evidence=None):
    obj=checked_json(quarantine)
    issues=[x for x in obj["issues"] if "score" in x["conflicts"]]
    supplied=checked_json(evidence).get("observations",[]) if evidence else []
    results=[]
    for issue in issues:
        key=issue["key"]
        # Evidence is operator-reviewed, not autonomously authenticated.
        # Only explicitly independent publishers and normal-time scope qualify.
        records=[x for x in supplied if x.get("key")==key and x.get("reviewed") is True
                 and x.get("period")=="REGULATION" and pair(x.get("score"))
                 and isinstance(x.get("publisher"),str) and x["publisher"].strip()
                 and isinstance(x.get("url"),str) and x["url"].startswith("https://")
                 and isinstance(x.get("evidence_sha256"),str) and re.fullmatch("[0-9a-f]{64}",x["evidence_sha256"])]
        scores={tuple(x["score"]) for x in records}
        publishers={x["publisher"].strip().casefold() for x in records}
        urls={x["url"] for x in records}
        digests={x["evidence_sha256"] for x in records}
        ready=len(scores)==1 and len(publishers)>=2 and len(urls)>=2 and len(digests)>=2
        results.append({"key":key,"original_scores":issue["conflicts"]["score"],"records":records,
                        "status":"OPERATOR_EVIDENCE_AGREES_REVIEW_REQUIRED" if ready else "UNRESOLVED",
                        "candidate_score":list(next(iter(scores))) if ready else None})
    return {"status":"CONFLICT_REVIEW_ONLY","score_conflicts":len(issues),"results":results,
            "promotion":"NO_GO","note":"No automatic correction. Publisher independence and evidence authenticity require human review."}


def compare(manifest,base,output):
    import pyarrow.parquet as pq
    source=checked_json(manifest);old=checked_json(base)
    if old.get("status")!="ISOLATED_RECONCILIATION_COMPLETE":
        raise ValueError("BASE_SCOPE")
    def rows(receipt):
        path=Path(receipt["path"]);data=path.read_bytes()
        if prev.sha(data)!=receipt["sha256"] or len(data)!=receipt["bytes"]:
            raise ValueError("PARQUET_HASH")
        pf=pq.ParquetFile(io.BytesIO(data))
        if pf.metadata.num_rows!=receipt["rows"]:
            raise ValueError("PARQUET_COUNT")
        return pf.read().to_pylist()
    def key(row):
        return (row["league"],row["season"],row["date"],team(row["league"],row,"home"),team(row["league"],row,"away"))
    existing={};same_pair=defaultdict(set)
    for item in old["partitions"]:
        for row in rows(item["parquet"]):
            k=key(row)
            if k in existing: raise ValueError("BASE_DUPLICATE")
            existing[k]=(row["home_score"],row["away_score"])
            same_pair[(*k[:2],*k[3:])].add(k[2])
    groups=defaultdict(list)
    for part in source["partitions"]:
        if part.get("parquet"):
            for row in rows(part["parquet"]): groups[key(row)].append(row)
    counts=Counter();review=[];candidates=[]
    for k,group in sorted(groups.items()):
        scores={tuple(x["reported_score"]) for x in group}
        counts["duplicate_source_rows"]+=len(group)-1
        if len(scores)>1 or (k in existing and existing[k] not in scores):
            counts["score_conflicts"]+=1;review.append({"key":k,"scores":sorted(scores),"base_score":existing.get(k)});continue
        if k in existing:
            counts["exact_overlap"]+=1;continue
        if same_pair.get((*k[:2],*k[3:])):
            counts["date_review"]+=1;review.append({"key":k,"reason":"DATE_REVIEW"});continue
        counts["local_only_candidates"]+=1
        candidates.append(group[0])
    result={"status":"CANDIDATE_COMPARISON","counts":dict(counts),"base_candidates":len(existing),
            "candidate_total_upper":len(existing)+len(candidates),
            "remaining_to_50000_estimate":max(0,50000-len(existing)-len(candidates)),
            "candidate_parquet":prev.parquet(candidates,Path(output)/"candidates") if candidates else None,
            "review":write_isolated({"issues":review,"promotion":"NO_GO"},Path(output)/"review"),
            "promotion":"NO_GO","note":"Exact/reviewed names only; unmapped aliases may inflate counts. Source formats and seasons incomplete."}
    return {**result,"manifest":write_isolated(result,Path(output)/"manifests")}


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    mode=p.add_mutually_exclusive_group()
    mode.add_argument("--collect",action="store_true")
    mode.add_argument("--review-conflicts",type=Path)
    mode.add_argument("--compare",type=Path)
    p.add_argument("--base",type=Path,default=Path(".local/v513/manifests/75ff642f51e4f7a96eec3de8c81e154b40680f595b6f9b33684277c68a39248e.json"))
    p.add_argument("--evidence",type=Path)
    p.add_argument("--allow-source-requests",action="store_true")
    p.add_argument("--max-files",type=int,default=len(CATALOG))
    p.add_argument("--output",type=Path,default=Path(".local/v514"))
    a=p.parse_args(argv)
    if a.collect:
        if not a.allow_source_requests: p.error("explicit source request approval required")
        result=collect(a.output,a.max_files)
    elif a.review_conflicts:
        result=conflict_review(a.review_conflicts,a.evidence)
        result["artifact"]=write_isolated(result,a.output/"review")
    elif a.compare:
        result=compare(a.compare,a.base,a.output)
    else:
        result=plan()
    print(json.dumps({k:v for k,v in result.items() if k!="partitions"},ensure_ascii=False))
    return 2 if result["status"]=="PARTIAL" else 0

if __name__=="__main__":
    raise SystemExit(main())
