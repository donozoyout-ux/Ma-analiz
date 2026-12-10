"""Local-only historical score observations and V5.10 Parquet staging."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime
import hashlib
import io
import json
from pathlib import Path

from app.jobs.dynamic_team_history import ISTANBUL, write_isolated
from app.jobs.v510_three_league_archive import SEASONS, FIELDS, valid_row, bulk_approved
from app.jobs.v511_history import name, pair

REVISION = "e6744429ee395bc86f247348c6184bb08d4eb361"
ROOT = "https://raw.githubusercontent.com/openfootball/football.json/" + REVISION + "/"
CATALOG = json.loads(Path(__file__).with_name("v512_catalog.json").read_text(encoding="utf-8"))
LEAGUE_MAP = {"en.1":"en.pl","de.1":"de.bl1","2":"pt.1","10":"nl.1","13":"sco.1"}
EXPECTED = {
    "2": {2024:(308,"f545e3698894702c34dd5c9414c63208386e4cc8bf4b9b052faf71ab5fb892bc"),2025:(308,"fa3049d051752f4c11235ef00c013289eb1d2a13aa2d761ed8ad54c0e7463437"),2026:(116,"84e566df024e6a43246524048aae4c33aecd1464f841ed9c102b5c963136595b")},
    "10": {2024:(321,"a7a1ec485f006a4363cf4db37cbeaeca97c65867275d1d1c8afee52002527c8a"),2025:(321,"f900dc2ef9dbfb427252d584300ba0ecfc1672fbf659ce094d53b2cac34b8674"),2026:(134,"36c56692373cefb5c9ce85c0b85f3cc8c08ec42897f4de327812069e0cbb013f")},
    "13": {2024:(234,"6efc35a8d7cb971dea0053a09acb786e8ae9a80dc28a638b4273731e51433f12"),2025:(234,"d5102988f0b86af85b5a0870dad4e6a1035dbab5d615d6020de1103b0cc59d9a"),2026:(101,"e442b476ee96e34c214854d6e54c517d815575ba08accffb2b84754ac67d629a")},
}
CUTOFF = date(2026,12,8)
PRIORITY = ("en.1","es.1","de.1","it.1","fr.1","be.1","tr.1","pt.1","nl.1","sco.1",
            "uefa.cl","at.1","ch.1","cz.1","gr.1")
CANDIDATES = (*PRIORITY,"uefa.el","uefa.ecl","dk.1","no.1","pl.1","se.1")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def git_blob(data):
    return hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest()


def immutable(path, data):
    path.parent.mkdir(parents=True,exist_ok=True)
    try:
        with path.open("xb") as handle:
            handle.write(data)
    except FileExistsError:
        pass
    if path.read_bytes()!=data:
        raise ValueError("LOCAL_CONTENT_CONFLICT")
    return {"path":str(path),"sha256":sha(data),"bytes":len(data)}


def parquet(rows, output):
    import pyarrow as pa
    import pyarrow.parquet as pq
    table=pa.Table.from_pylist(rows)
    sink=io.BytesIO()
    pq.write_table(table,sink,compression="zstd")
    data=sink.getvalue()
    receipt=immutable(Path(output)/(sha(data)+".parquet"),data)
    actual=Path(receipt["path"]).read_bytes()
    if sha(actual)!=receipt["sha256"] or pq.read_table(io.BytesIO(actual)).to_pylist()!=rows:
        raise ValueError("PARQUET_READBACK")
    return {**receipt,"rows":len(rows)}


def validate_partitions(directory, expected=EXPECTED):
    reports, ids, fixtures = [],set(),set()
    for league, years in expected.items():
        for year,(count,digest) in years.items():
            path=Path(directory)/(digest+".json")
            data=path.read_bytes()
            if sha(data)!=digest:
                raise ValueError("PARTITION_HASH")
            obj=json.loads(data)
            season=SEASONS[league][year]
            if (obj.get("schema"),obj.get("league"),obj.get("season"),obj.get("year"),obj.get("cutoff"),obj.get("promotion")) != ("v510-partition-v1",league,season,year,CUTOFF.isoformat(),"NO_GO"):
                raise ValueError("PARTITION_SCOPE")
            if not bulk_approved(obj.get("license_review"),league):
                raise ValueError("PARTITION_REVIEW_RECORD")
            rows=obj["rows"]
            if len(rows)!=count or obj.get("unique_matches")!=count:
                raise ValueError("PARTITION_COUNT")
            coverage={field:sum(type(row.get(field)) is int for row in rows) for field in FIELDS}
            coverage["regulation_verified"]=sum(row.get("regulation_verified") is True for row in rows)
            if coverage!=obj.get("coverage"):
                raise ValueError("PARTITION_COVERAGE")
            clean=[]
            for row in rows:
                valid_row(row,league,CUTOFF)
                day=datetime.fromisoformat(row["kickoff_utc"]).astimezone(ISTANBUL).date()
                if str(row.get("season"))!=season or not date(year,7,1)<=day<date(year+1,7,1):
                    raise ValueError("ROW_SEASON")
                mid=str(row["provider_match_id"])
                fixture=(league,year,day,str(row["home_provider_team_id"]),str(row["away_provider_team_id"]))
                if mid in ids or fixture in fixtures:
                    raise ValueError("DUPLICATE_MATCH")
                ids.add(mid);fixtures.add(fixture)
                if name(row["home_team"])==name(row["away_team"]):
                    raise ValueError("ROW_TEAM")
                clean.append({**row,"canonical_league":LEAGUE_MAP[league],"canonical_season":f"{year}-{year+1}",
                              "date":day.isoformat(),"independent_final_verified":False,
                              "regulation_verified":row.get("regulation_verified") is True})
            reports.append((obj,clean,digest))
    return reports


def convert(directory,output):
    partitions=validate_partitions(directory)
    receipts=[]
    for obj,rows,digest in partitions:
        receipt=parquet(rows,Path(output)/"bzzoiro"/"partitions")
        receipts.append({"league":obj["league"],"season":obj["season"],"year":obj["year"],
                         "input_sha256":digest,"coverage":obj["coverage"],"license_review":obj["license_review"],
                         "parquet":receipt})
    report={"status":"LOCAL_PARQUET_VERIFIED","matches":sum(x["parquet"]["rows"] for x in receipts),
            "parquet_bytes":sum(x["parquet"]["bytes"] for x in receipts),"partitions":receipts,
            "promotion":"NO_GO","r2_writes":0,"postgresql_writes":0}
    return {**report,"manifest":write_isolated(report,Path(output)/"manifests")}


def ordered_paths():
    return sorted(CATALOG,key=lambda p:(PRIORITY.index(p.split("/")[1][:-5]) if p.split("/")[1][:-5] in PRIORITY else len(PRIORITY),p))


def plan():
    missing=[f"{year}-{str(year+1)[-2:]}/{league}.json" for league in CANDIDATES for year in range(2020,2027)
             if not (league=="uefa.ecl" and year==2020) and f"{year}-{str(year+1)[-2:]}/{league}.json" not in CATALOG]
    return {"status":"DRY_RUN","target":50000,"revision":REVISION,"available_files":len(CATALOG),
            "missing_candidate_files":missing,"source_requests":0,"promotion":"NO_GO"}


def parse_source(path,data,before):
    if path not in CATALOG or git_blob(data)!=CATALOG[path]:
        raise ValueError("SOURCE_BLOB_MISMATCH")
    payload=json.loads(data)
    if not isinstance(payload,dict) or not isinstance(payload.get("name"),str) or not isinstance(payload.get("matches"),list):
        raise ValueError("SOURCE_SCHEMA")
    year=int(path[:4]);season=f"{year}-{year+1}"
    code=path.split("/")[1][:-5];league=LEAGUE_MAP.get(code,code)
    rows={};undated=scoreless=outside=0
    for source_index, row in enumerate(payload["matches"]):
        if not isinstance(row,dict):
            raise ValueError("SOURCE_ROW")
        score=row.get("score")
        if score is None or score == {} or score == []:
            ft=None
        elif isinstance(score,dict):
            ft=score.get("ft")
        elif isinstance(score,list) and pair(score):
            ft=score
        else:
            raise ValueError("SOURCE_SCORE_SCHEMA")
        if ft is not None and not pair(ft):
            raise ValueError("SOURCE_SCORE")
        if not row.get("date"):
            undated+=1;continue
        day=date.fromisoformat(row["date"])
        # Pandemic-delayed 2020 fixtures may fall outside July windows; do not silently remap.
        if not date(year,7,1)<=day<date(year+1,7,1) or day>=before:
            outside+=1;continue
        if ft is None:
            scoreless+=1;continue
        home,away=name(row["team1"]),name(row["team2"])
        if home==away:
            raise ValueError("SOURCE_TEAM")
        key=(league,season,day.isoformat(),home,away)
        record={"league":league,"season":season,"date":day.isoformat(),"home_team":row["team1"],
                "away_team":row["team2"],"reported_score":ft,"source":"openfootball","source_url":ROOT+path,
                "source_match_index":source_index,"source_revision":REVISION,"source_licence":"CC0-1.0","final_confirmed":False,
                "score_format":"pair" if isinstance(score,list) else "ft_object",
                "regulation_verified":False,"kickoff_utc":None}
        if key in rows and rows[key]["reported_score"]!=ft:
            raise ValueError("SOURCE_SCORE_CONFLICT")
        rows.setdefault(key,record)
    return {"source_path":path,"source_name":payload["name"],"raw_sha256":sha(data),"source_blob":CATALOG[path],
            "source_rows":len(payload["matches"]),"scoreless":scoreless,"undated":undated,"outside_cutoff_or_season":outside,
            "rows":list(rows.values())}


def collect(output, *, before=CUTOFF, max_files=104, fetch=None):
    import httpx
    if not 1<=max_files<=len(CATALOG) or before>datetime.now(ISTANBUL).date():
        raise ValueError("COLLECTION_BOUNDS")
    output=Path(output);reports=[];requests=0
    def download(path):
        with httpx.stream("GET",ROOT+path,follow_redirects=False,timeout=30) as response:
            response.raise_for_status()
            data=bytearray()
            for chunk in response.iter_bytes():
                if len(data)+len(chunk)>4_000_000:
                    raise ValueError("SOURCE_SIZE")
                data.extend(chunk)
        return bytes(data)
    for path in ordered_paths():
        cache=output/"openfootball"/"raw"/(CATALOG[path]+".json")
        try:
            if cache.exists():
                data=cache.read_bytes()
            elif requests<max_files:
                requests+=1
                data=(fetch or download)(path)
                if len(data)>4_000_000 or git_blob(data)!=CATALOG[path]:
                    raise ValueError("SOURCE_INTEGRITY")
                immutable(cache,data)
            else:
                reports.append({"source_path":path,"status":"REQUEST_BUDGET_PENDING"});continue
            report=parse_source(path,data,before)
            rows=report.pop("rows")
            receipt=parquet(rows,output/"openfootball"/"partitions") if rows else None
            reports.append({**report,"status":"LOCAL_SCORE_OBSERVATIONS","matches":len(rows),"parquet":receipt})
        except (ValueError,KeyError,TypeError,AttributeError,OSError,httpx.HTTPError) as exc:
            reports.append({"source_path":path,"status":"BLOCKED","reason":type(exc).__name__})
    result={"status":"PARTIAL" if any(x["status"]!="LOCAL_SCORE_OBSERVATIONS" for x in reports) else "LOCAL_COLLECTION_COMPLETE",
            "target":50000,"source_requests":requests,"score_observations":sum(x.get("matches",0) for x in reports),
            "parquet_bytes":sum((x.get("parquet") or {}).get("bytes",0) for x in reports),
            "cutoff":before.isoformat(),"partitions":reports,"promotion":"NO_GO",
            "note":"Source observations, not net new R2 matches. Missing catalogue files and cross-source reconciliation remain.",
            "r2_writes":0,"postgresql_writes":0}
    return {**result,"manifest":write_isolated(result,output/"manifests")}


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    mode=p.add_mutually_exclusive_group()
    mode.add_argument("--convert-v510",action="store_true")
    mode.add_argument("--collect-openfootball",action="store_true")
    p.add_argument("--allow-source-requests",action="store_true")
    p.add_argument("--max-files",type=int,default=104)
    p.add_argument("--before",type=date.fromisoformat,default=CUTOFF)
    p.add_argument("--input",type=Path,default=Path(".local/v510-archive/partitions"))
    p.add_argument("--output",type=Path,default=Path(".local/v512"))
    a=p.parse_args(argv)
    if a.convert_v510:
        result=convert(a.input,a.output)
    elif a.collect_openfootball:
        if not a.allow_source_requests:
            p.error("explicit source requests required")
        result=collect(a.output,before=a.before,max_files=a.max_files)
    else:
        result=plan()
    print(json.dumps(result,ensure_ascii=False))
    return 2 if result["status"]=="PARTIAL" else 0


if __name__=="__main__":
    raise SystemExit(main())
