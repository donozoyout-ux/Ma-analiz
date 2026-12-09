"""Explicit local daily orchestration and evidence-inbox settlement.
No provider requests, no live writes. Pending predictions remain immutable.
"""
from pathlib import Path
from collections import Counter
from datetime import datetime,timezone
import argparse,json
from app.jobs import v6_preview as preview,v6_prediction_ledger as ledger
from app.jobs.v514_history import checked_json
from app.jobs.dynamic_team_history import write_isolated,ISTANBUL

def settle_inbox(inbox,root=ledger.ROOT):
    counts=Counter();issues=[]
    for path in sorted(Path(inbox).glob("*.json")):
        try:
            obj=checked_json(path)
            fid=obj["fixture_id"]
            pred=Path(root)/"predictions"/(ledger.key_for(fid)+".json")
            if not pred.exists():counts["NO_PREDICTION"]+=1;continue
            status,_=ledger.settle(pred,path,root);counts[status]+=1
        except (ValueError,KeyError,TypeError,OSError) as exc:
            counts["HELD"]+=1;issues.append({"file":path.name,"reason":str(exc)})
    return {"counts":dict(counts),"issues":issues}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--manifest",type=Path,default=preview.MANIFEST)
    p.add_argument("--inbox",type=Path,default=ledger.ROOT/"outcomes")
    p.add_argument("--record-predictions",action="store_true")
    p.add_argument("--settle-only",action="store_true")
    a=p.parse_args()
    before=ledger.report()
    result=settle_inbox(a.inbox)
    report={"day":datetime.now(ISTANBUL).date().isoformat(),"before":before,"settlement":result,"promotion":"NO_GO"}
    if not a.settle_only:
        summary,fixtures=preview.build(a.manifest)
        counts=Counter()
        if a.record_predictions:
            for fixture in fixtures:
                status,_=ledger.capture(fixture,summary["archive_sha256"],summary["model_receipt"]);counts[status]+=1
        report.update(archive_sha256=summary["archive_sha256"],europe=summary["europe"],ranking=summary["ranking"],capture=dict(counts))
    report["after"]=ledger.report()
    receipt=write_isolated(report,preview.ROOT/"daily-reports")
    print(json.dumps({"settlement":result,"ledger":report["after"],"capture":report.get("capture",{}),"europe":report.get("europe"),"receipt":receipt,"production":"NO_GO"},ensure_ascii=False))
if __name__=="__main__":main()
