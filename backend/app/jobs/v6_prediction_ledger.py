"""Local append-only prediction receipts and separately supplied outcome evidence.
Not cryptographic proof of wall-clock time or independent provider validation.
No HTTP, DB, R2, or deployment operations.
"""
from pathlib import Path
from datetime import datetime,timezone
import argparse,json,hashlib,math
from app.jobs.dynamic_team_history import write_isolated,ISTANBUL
from app.jobs.v514_history import checked_json
from app.jobs.v517_evidence import aware
from app.jobs.v511_inventory import pair
from app.analysis.local_model_selection import MARKETS
from app.analysis.local_calibration import Scores

ROOT=Path(".local/v6-final/prediction-ledger")

def canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,allow_nan=False).encode("utf-8")

def key_for(fixture_id):
    return hashlib.sha256(str(fixture_id).encode()).hexdigest()

def validate_probs(market,p):
    if not isinstance(p,list) or len(p)!=(3 if market=="1X2" else 2) or any(type(v) not in (int,float) or not math.isfinite(v) or not 0<=v<=1 for v in p) or abs(sum(p)-1)>1e-8:
        raise ValueError("PREDICTION_PROBABILITY")

def read_entry(path,kind):
    path=Path(path);obj=json.loads(path.read_bytes())
    if obj.get("kind")!=kind or obj.get("promotion")!="NO_GO":raise ValueError("LEDGER_KIND")
    if hashlib.sha256(canonical(obj["payload"])).hexdigest()!=obj["sha256"]:raise ValueError("LEDGER_HASH")
    return obj

def exclusive(root,key,kind,payload):
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    path=root/(key+".json")
    envelope={"kind":kind,"payload":payload,"sha256":hashlib.sha256(canonical(payload)).hexdigest(),"promotion":"NO_GO"}
    try:
        with path.open("xb") as handle:handle.write(canonical(envelope))
        return "CREATED",envelope
    except FileExistsError:
        existing=read_entry(path,kind)
        return "EXISTS",existing

def capture(fixture,archive_sha,model_receipt,root=ROOT,now=None):
    now=now or datetime.now(timezone.utc)
    kickoff=aware(fixture.get("kickoff"))
    if kickoff is None or now.utcoffset() is None or kickoff<=now: return "KICKOFF_UNPROVEN_OR_PASSED",None
    if kickoff.astimezone(ISTANBUL).date().isoformat()!=fixture["date"]:return "KICKOFF_DATE_CONFLICT",None
    if fixture.get("fixture_status") not in {"SCHEDULED","NOT_STARTED","TIMED","UPCOMING","NS"}:return "FIXTURE_STATUS_UNPROVEN",None
    if fixture.get("model_cutoff")!=now.astimezone(ISTANBUL).date().isoformat():return "STALE_MODEL_CUTOFF",None
    if not fixture.get("bulletin_sha256") or not fixture.get("ordered_teams"):return "FIXTURE_EVIDENCE_MISSING",None
    predictions={}
    for market,m in fixture.get("hybrid",{}).items():
        if m.get("status")!="EXPERIMENTAL":continue
        validate_probs(market,m["probabilities"]);predictions[market]=m
    if not predictions:return "NO_ELIGIBLE_PREDICTIONS",None
    payload={"fixture_id":fixture["id"],"kickoff":kickoff.isoformat(),"captured_at":now.isoformat(),
             "date":fixture["date"],"competition":fixture["competition"],"ordered_teams":fixture["ordered_teams"],
             "archive_sha256":archive_sha,"bulletin_sha256":fixture["bulletin_sha256"],"model_receipt":model_receipt,
             "model_cutoff":fixture["model_cutoff"],"predictions":predictions,"evidence":"LOCAL_CLOCK_SOURCE_REPORTED"}
    status,entry=exclusive(Path(root)/"predictions",key_for(fixture["id"]),"prediction",payload)
    if status=="EXISTS" and any(entry["payload"][k]!=payload[k] for k in ("fixture_id","kickoff","ordered_teams","competition","date")):raise ValueError("FIXTURE_REVISION_CONFLICT")
    return status,entry

def settle(prediction_path,outcome_path,root=ROOT,now=None):
    pred=read_entry(prediction_path,"prediction");p=pred["payload"]
    outcome=checked_json(outcome_path)
    now=now or datetime.now(timezone.utc)
    kickoff=aware(p["kickoff"]);captured=aware(p["captured_at"]);observed=aware(outcome.get("observed_at"))
    if not kickoff or not captured or not observed or not captured<kickoff<observed<=now:raise ValueError("OUTCOME_TIME")
    for field in ("fixture_id","competition","date","ordered_teams"):
        if outcome.get(field)!=p[field]:raise ValueError("OUTCOME_SCOPE")
    if outcome.get("status")!="FINAL" or outcome.get("regulation_verified") is not True or not outcome.get("source_receipts"):raise ValueError("OUTCOME_EVIDENCE_REQUIRED")
    score=pair(outcome.get("score"))
    if score is None:raise ValueError("OUTCOME_SCORE")
    x,y=score;actual={"1X2":0 if x>y else 1 if x==y else 2,"OVER_2_5":int(x+y>2),"BTTS":int(x>0 and y>0)}
    for field,line in MARKETS.items():
        value=pair(outcome.get(field))
        if value is not None:actual[field.upper()+"_OVER_"+str(line)+".5"]=int(sum(value)>line)
    scores=Scores();measured={}
    for market,m in p["predictions"].items():
        if market not in actual:continue
        probs=m["probabilities"];validate_probs(market,probs)
        scores.add(market,probs if market=="1X2" else probs[1],actual[market])
        measured[market]={"actual":actual[market],"model":m["model"],**scores.report()[market]}
    payload={"fixture_id":p["fixture_id"],"prediction_sha256":pred["sha256"],"outcome_sha256":Path(outcome_path).stem,
             "measured":measured,"missing_markets":sorted(set(p["predictions"])-set(measured)),
             "evidence":"OPERATOR_SUPPLIED_REGULATION_CLAIM_NOT_INDEPENDENTLY_VERIFIED"}
    status,entry=exclusive(Path(root)/"settlements",key_for(p["fixture_id"]),"settlement",payload)
    if status=="EXISTS" and entry["payload"]!=payload:raise ValueError("SETTLEMENT_REVISION_CONFLICT")
    return status,entry

def report(root=ROOT):
    root=Path(root);preds={};totals={};settled=0
    for path in sorted((root/"predictions").glob("*.json")):
        item=read_entry(path,"prediction");preds[item["payload"]["fixture_id"]]=item
    for path in sorted((root/"settlements").glob("*.json")):
        p=read_entry(path,"settlement")["payload"];original=preds.get(p["fixture_id"])
        if not original or original["sha256"]!=p["prediction_sha256"]:raise ValueError("SETTLEMENT_LINK")
        settled+=1
        for market,m in p["measured"].items():
            key=market+":"+m["model"];t=totals.setdefault(key,{"matches":0,"log_loss":0.,"brier":0.,"accuracy":0.})
            t["matches"]+=1
            for f in ("log_loss","brier","accuracy"):t[f]+=m[f]
    for t in totals.values():
        for f in ("log_loss","brier","accuracy"):t[f]/=t["matches"]
    return {"predictions":len(preds),"settled":settled,"pending":len(preds)-settled,"markets":totals,
            "evidence":"LOCAL_EXPLORATORY","publishable":False,"promotion":"NO_GO"}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--prediction",type=Path);p.add_argument("--outcome",type=Path)
    a=p.parse_args()
    if bool(a.prediction)!=bool(a.outcome):p.error("Both prediction and outcome required")
    if a.prediction:print(json.dumps(settle(a.prediction,a.outcome),ensure_ascii=False))
    print(json.dumps(report(),ensure_ascii=False))
if __name__=="__main__":main()
