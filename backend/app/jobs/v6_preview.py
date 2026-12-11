"""Local V6 preview and immutable analysis receipts, with optional verified R2 reads."""
import argparse
from collections import Counter
from datetime import date, datetime
from pathlib import Path
import json

from fastapi import FastAPI, HTTPException
from app.jobs import v514_history as txt, v515_archive as stage, v516_readiness as ready, v517_evidence as ev
from app.jobs.v511_inventory import norm, pair
from app.jobs.v6_final import ALIASES
from app.jobs.v519_bulletin_history import BULLETIN
from app.analysis.local_hybrid import HybridState
from app.analysis.local_europe import Europe
from app.jobs import v6_prediction_ledger as ledger
from app.analysis import local_rating as rating, local_calibration as calibration, local_model_selection as selection
from app.jobs.dynamic_team_history import ISTANBUL, write_isolated
from app.archive import v6_cc0

ROOT=Path(".local/v6-final")
MANIFEST=ROOT/"manifests/26fb6ced0378fda08540211905f0ee1183aaff12aebfba51a1bbf46474aceb0d.json"
FIELDS=("corners_for","corners_against","yellow_cards","red_cards","first_half_corners_for","first_half_corners_against")

def read_archive(manifest):
    manifest=Path(manifest)
    m=txt.checked_json(manifest)
    if m["status"]!="FINAL_LOCAL_REVIEW" or any(m.get(k)!=0 for k in ("r2_writes","postgresql_writes","render_operations")):
        raise ValueError("PREVIEW_MANIFEST_SCOPE")
    root=manifest.parent.parent
    rows=[];keys=set();counts=Counter()
    for p in m["partitions"]:
        for row in stage.read_receipt(p["parquet"],root):
            k=ready.archive_key(row)
            if k in keys or k[:2]!=(p["league"],p["season"]): raise ValueError("PREVIEW_PARTITION")
            keys.add(k);rows.append(row)
            for f in ready.FIELDS: counts[f]+=int(pair([row.get("home_"+f),row.get("away_"+f)]) is not None)
    if len(rows)!=m["rows"] or dict(counts)!=m["coverage"]: raise ValueError("PREVIEW_COUNT")
    receipt=m["detail"];path=Path(receipt["path"])
    if not path.resolve().is_relative_to((root/"reports").resolve()) or path.stem!=receipt["sha256"]: raise ValueError("PREVIEW_DETAIL_PATH")
    detail=txt.checked_json(path)
    if len(detail["slots"])!=m["bulletin_slots"]: raise ValueError("PREVIEW_SLOTS")
    return m,rows,detail

def team_rows(rows,lg,name,pid=None):
    variants={norm(name)}
    alias=ALIASES.get(name)
    if alias and alias[0]==lg: variants.update(norm(x) for x in alias[1])
    output=[]
    for row in rows:
        if row["league"]!=lg: continue
        hit=[]
        for side in ("home","away"):
            token=json.loads(row[side+"_identity"])
            if (pid is not None and token==["bzzoiro",pid]) or (norm(row[side+"_team"]) in variants and (pid is None or token[0]=="name" or token==["bzzoiro",pid])):
                hit.append(side)
        if len(hit)==1: output.append(row)
    return output

def metrics(window):
    result={}
    for f in FIELDS:
        v=window.get(f,{})
        if v.get("sample_size",0)>0 and v.get("average") is not None:
            result[f]={"average":v["average"],"matches":v["sample_size"],"total":v["total"]}
        else: result[f]=None
    return result

def profile(rows,lg,name,cutoff,pid=None):
    alias=ALIASES.get(name)
    variants=alias[1] if alias and alias[0]==lg else ()
    p=ev.safe_profile(team_rows(rows,lg,name,pid),lg,name,cutoff,provider_team_id=pid,aliases=variants)
    return format_profile(name, p["preview"], p["strict"]["coverage"]["eligible"])

def format_profile(name, preview, strict_eligible):
    windows={}
    for n in ("5","10","20"):
        tw=preview["technical_windows"][n]
        venue=preview.get("technical_venue_windows",{}).get(n,{})
        windows[n]={"fixtures":tw["matches"],"metrics":metrics(tw),"home":metrics(venue.get("home",{})),"away":metrics(venue.get("away",{}))}
    return {"team":name,"windows":preview["windows"],"home":preview["home"],"away":preview["away"],
            "technical":{"status":"AVAILABLE" if any(v for w in windows.values() for v in w["metrics"].values()) else "NOT_AVAILABLE","windows":windows},
            "venue_windows":preview["venue_windows"],"strict_eligible":strict_eligible,"raw_technical_windows":preview["technical_windows"]}

def build(manifest, *, cc0_manifest=None, staged_rows=None):
    m,rows,detail=read_archive(manifest)
    if cc0_manifest is not None:
        if staged_rows is not None:
            raise ValueError("PREVIEW_CC0_SOURCE_CONFLICT")
        staged_rows = v6_cc0.read_local(cc0_manifest)
    if staged_rows is not None:
        rows = v6_cc0.add_candidates(rows, ({**r, "field_evidence_json": "{}"} for r in staged_rows))
    today_date = datetime.now(ISTANBUL).date()
    coverage_fields = {field: sum(pair([row.get("home_" + field), row.get("away_" + field)]) is not None
                                   for row in rows) for field in ready.FIELDS}
    slots=detail["slots"];by_slot={(s["fixture_id"],s["team"]):s for s in detail["collection"]}
    fixtures={};coverage=Counter();missing=[];models={}
    def model_at(day):
        if day not in models:models[day]=rating.replay(rows,day)
        return models[day][0]
    for s in sorted(slots, key=lambda slot: not slot["competition"].startswith("uefa.")):
        key=(s["fixture_id"],s["team"]);item=by_slot.get(key,{})
        lg=item.get("domestic") if item.get("status") in {"HISTORY_CHECKED","HISTORY_REUSED"} else None
        pid=item.get("provider_team_id")
        cutoff=ready.cutoff_at(min(date.fromisoformat(s["fixture_date"]),today_date))
        if lg and pid:
            p=profile(rows,lg,s["team"],cutoff,pid)
        else:
            p=profile([],"",s["team"],cutoff)
        flags={}
        model=model_at(cutoff.date().isoformat())
        p["rating"]=model.team((lg,"bzzoiro",pid)) if lg and pid else None
        p["rating_key"]=[lg,"bzzoiro",pid] if lg and pid else None
        for n in ("5","10","20"):
            win=p["technical"]["windows"][n]
            flags[n]=win["fixtures"]==int(n) and all(v is not None and v["matches"]==int(n) for v in win["metrics"].values())
            coverage["full_"+n]+=int(flags[n])
        if not flags["20"]: missing.append({"fixture_id":s["fixture_id"],"team":s["team"],"status":item.get("status","NOT_CHECKED"),"windows":flags})
        fixtures.setdefault(s["fixture_id"],{"id":s["fixture_id"],"date":s["fixture_date"],"competition":s["competition"],"teams":[]})["teams"].append(p)
    bulletin=txt.checked_json(BULLETIN)
    sources={f["id"]:f for f in bulletin["matches"]}
    if any(len(f["teams"])!=2 for f in fixtures.values()): raise ValueError("PREVIEW_FIXTURE_SIDES")
    for fixture in fixtures.values():
        teams=fixture["teams"]
        fixture["bot"]={str(n):rating.comment(teams,n) for n in (5,10,20)}
    today=today_date.isoformat()
    model,exploratory=rating.replay(rows,today)
    _,strict=rating.replay(rows,today,strict=True)
    calibrated=calibration.calibration(rows,today)
    bridges=calibration.bridge(rows,today)
    competition=selection.tournament(rows,today)
    states={}
    europe=Europe(rows,today)
    european_test=europe.calibrated()
    # Freeze model selection before the fixture date; no future-date selection.
    for fixture in fixtures.values():
        source=sources.get(fixture["id"],{})
        ordered=[source.get("home_team"),source.get("away_team")]
        if all(ordered) and set(ordered)=={t["team"] for t in fixture["teams"]}:
            fixture["teams"].sort(key=lambda t:ordered.index(t["team"]))
            fixture["ordered_teams"]=ordered
        fixture["kickoff"]=source.get("start_time") or source.get("kickoff_utc")
        fixture["fixture_status"]=str(source.get("status") or "").upper()
        fixture["bulletin_sha256"]=BULLETIN.stem
        day=min(fixture["date"],today);fixture["model_cutoff"]=day
        if day!=today or not fixture.get("ordered_teams"):
            fixture["hybrid"]={};continue
        if day not in states:states[day]=HybridState(rows,day)
        keys=[t["rating_key"] for t in fixture["teams"]]
        predictions = states[day].predict(*(tuple(k) if k else None for k in keys), competition, day)
        fixture["hybrid"] = {
            market: output if output["probabilities"] is None or
                competition.get("markets", {}).get(market, {}).get("decision") == "EXPERIMENTAL_CANDIDATE"
            else {"status": "MODEL_PUBLICATION_THRESHOLD_NOT_MET", "probabilities": None}
            for market, output in predictions.items()
        }
        fixture["europe_elo"]=europe.compare(*keys)
        fixture["europe_diagnostics"]=europe.diagnose(*keys)
        if fixture["competition"].startswith("uefa.") or (all(keys) and keys[0][0]!=keys[1][0]):
            fixture["hybrid"]={k:{"status":"CUP_MODEL_NOT_VALIDATED","probabilities":None} for k in fixture["hybrid"]}
            fixture["hybrid"].update(europe.predict(*keys,european_test))
    model_receipt=write_isolated({"archive_sha256":Path(manifest).stem,"cutoff":today,"tournament":competition,"european_test":european_test,"promotion":"NO_GO"},ROOT/"model-receipts")
    summary={"archive_coverage":coverage_fields,"european_test":european_test,"europe":europe.report(),"model_receipt":model_receipt,"ledger":ledger.report(),"model_tournament":competition,"calibration":calibrated,"cross_league":bridges,"rating_scope":"LEAGUE_LOCAL","ranking":{lg:model.rank(lg) for lg in sorted({k[0] for k in model.count})},"backtest":{"exploratory":exploratory,"strict":strict},"status":"ISOLATED_SOURCE_REPORTED_PREVIEW","rows":len(rows),"slots":len(slots),"fixtures":len(fixtures),"full_coverage":dict(coverage),
             "missing":missing,"blockers":m["blockers"],"publishable":False,"production":"NO_GO","archive_sha256":Path(manifest).stem}
    return summary,list(fixtures.values())

def create_app(summary,fixtures):
    app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
    @app.get("/api/v1/v6-preview")
    def preview():
        return {"summary":summary,"fixtures":fixtures}
    return app

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--manifest",type=Path,default=MANIFEST)
    source = p.add_mutually_exclusive_group()
    source.add_argument("--cc0-manifest", type=Path, help="Optional content-addressed local CC0 package")
    source.add_argument("--staged-r2", action="store_true", help="Read and verify the approved CC0 staging package")
    p.add_argument("--serve",action="store_true")
    p.add_argument("--record-predictions",action="store_true",help="Explicit local-only pre-match receipt creation")
    p.add_argument("--daily",action="store_true",help="Recompute immutable local daily rating snapshot from explicit manifest")
    a=p.parse_args()
    if a.staged_r2:
        from app.storage.r2 import R2ObjectStore
        from app.api.bundesliga_r2_archive import BUCKET

        if a.record_predictions:
            p.error("A staged R2 preview cannot record predictions")
        store = R2ObjectStore()
        try:
            if store.bucket != BUCKET:
                raise ValueError("ARCHIVE_BUCKET_MISMATCH")
            rows = v6_cc0.read_objects(store, v6_cc0.APPROVED_MANIFEST_SHA256)
        finally:
            store.client.close()
        summary, fixtures = build(a.manifest, staged_rows=rows)
    else:
        summary,fixtures=build(a.manifest, cc0_manifest=a.cc0_manifest)
    if a.record_predictions:
        counts=Counter()
        for fixture in fixtures:
            status,_=ledger.capture(fixture,summary["archive_sha256"],summary["model_receipt"]);counts[status]+=1
        summary["ledger"]=ledger.report()
        print(json.dumps({"prediction_capture":dict(counts),"ledger":summary["ledger"]},ensure_ascii=False),flush=True)
    report=write_isolated({**summary,"promotion":"NO_GO"},ROOT/"preview-reports")
    print(json.dumps({**summary,"missing_count":len(summary["missing"]),"report":report},ensure_ascii=False),flush=True)
    if a.daily:
        daily=write_isolated({"day":datetime.now(ISTANBUL).date().isoformat(),"archive_sha256":a.manifest.stem,"ranking":summary["ranking"],"calibration":summary["calibration"],"model_tournament":summary["model_tournament"],"cross_league":summary["cross_league"],"promotion":"NO_GO"},ROOT/"rating-daily")
        print(json.dumps({"daily_snapshot":daily,"production":"NO_GO"},ensure_ascii=False),flush=True)
    if a.serve:
        import uvicorn
        uvicorn.run(create_app(summary,fixtures),host="127.0.0.1",port=8000)
if __name__=="__main__":main()
