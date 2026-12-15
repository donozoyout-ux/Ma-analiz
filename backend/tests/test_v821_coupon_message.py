from copy import deepcopy
from datetime import datetime,timedelta,timezone
import json

import httpx
import pytest

from app.analysis.v81_paper_coupon import daily_coupon,coupon_message
from app.notifications.v82_summary import IsolatedLedger,send_rehearsal,send_daily_coupon_rehearsal
from app.storage.r2_prediction_ledger import digest

NOW=datetime(2026,12,15,12,tzinfo=timezone.utc)
DAY="2026-12-15"


def state():
    rows,predictions=[],{}
    for i in range(3):
        mid=str(i)
        kickoff=(NOW+timedelta(hours=1+i)).isoformat()
        p=dict(match_id=mid,home_team="Home "+mid,away_team="Away "+mid,league="de.bl1",day=DAY,
               created_at=(NOW-timedelta(minutes=10)).isoformat(),kickoff=kickoff,
               forecast=dict(publishable=False,output={"1X2":[.5,.3,.2]}))
        predictions[mid]=dict(payload=p,sha256=digest(p),publishable=False)
        rows.append(dict(id=mid,home_team=p["home_team"],away_team=p["away_team"],league_id=p["league"],
                         status="NOT_STARTED",kickoff_time=kickoff,score=None))
    return dict(days={DAY:rows},predictions=predictions)


def test_daily_coupon_integrity_and_no_invented_odds():
    s=state()
    before=deepcopy(s)
    c=daily_coupon(s,NOW,DAY)
    assert c["payload"]["paper"] and not c["payload"]["publishable"]
    assert len(c["payload"]["legs"])==3
    assert c["payload"]["total_odds"] is None
    assert all(l["odds"] is None for l in c["payload"]["legs"])
    assert s==before
    assert "Toplam oran: doğrulanmış piyasa verisi yok." in coupon_message(c)
    c["payload"]["legs"][0]["selection"]="X"
    with pytest.raises(ValueError,match="INTEGRITY"):
        coupon_message(c)


def test_expired_and_conflicting_fixtures_excluded():
    s=state()
    s["days"][DAY][0]["status"]="FINISHED"
    s["days"][DAY][1]["schedule_conflict"]=True
    assert daily_coupon(s,NOW,DAY) is None
    s=state()
    s["predictions"]["0"]["payload"]["created_at"]=NOW.isoformat()
    s["predictions"]["0"]["sha256"]="invalid"
    assert len(daily_coupon(s,NOW,DAY)["payload"]["legs"])==2


def test_summary_and_coupon_have_separate_dedup_keys(tmp_path):
    s=state()
    texts=[]
    def handler(req):
        texts.append(json.loads(req.content)["text"])
        return httpx.Response(200,json={"ok":True})
    transport=httpx.MockTransport(handler)
    ledger=IsolatedLedger(tmp_path)
    assert send_rehearsal(ledger,transport,day=DAY,text="Günlük özet")=="MOCK_SENT"
    assert send_daily_coupon_rehearsal(ledger,transport,s,NOW,DAY)=="MOCK_SENT"
    assert send_daily_coupon_rehearsal(IsolatedLedger(tmp_path),transport,s,NOW,DAY)=="DEDUPED_OR_UNCERTAIN"
    assert send_rehearsal(ledger,transport,day=DAY,text="Günlük özet")=="DEDUPED_OR_UNCERTAIN"
    assert len(texts)==2
    assert "Sanal kupon örneği" in texts[1]
    assert (tmp_path/("coupon-"+DAY+".json")).exists()
    assert send_daily_coupon_rehearsal(ledger,transport,s,NOW+timedelta(hours=2),DAY)=="STALE_COUPON"


def test_no_coupon_means_no_message(tmp_path):
    s=state()
    s["days"][DAY]=[]
    transport=httpx.MockTransport(lambda req:pytest.fail("Unexpected send"))
    assert send_daily_coupon_rehearsal(IsolatedLedger(tmp_path),transport,s,NOW,DAY)=="NO_ELIGIBLE_COUPON"
