from app.analysis.local_hybrid import HybridState
from app.jobs import v6_prediction_ledger as ledger
from app.jobs.dynamic_team_history import write_isolated
from datetime import datetime,timezone
import json,pytest

def test_hybrid_missing_cross_league():
    s=HybridState([],"2026-12-09")
    assert all(v["probabilities"] is None for v in s.predict(("en.pl","bzzoiro",1),("it.1","bzzoiro",2),{},"2026-12-09").values())

def test_capture_exclusive_and_settlement(tmp_path):
    now=datetime(2026,12,9,10,tzinfo=timezone.utc)
    fixture={"id":"x","date":"2026-12-09","competition":"en.pl","kickoff":"2026-12-09T18:00:00+00:00","fixture_status":"SCHEDULED",
             "model_cutoff":"2026-12-09","bulletin_sha256":"a"*64,"ordered_teams":["A","B"],"hybrid":{"1X2":{"status":"EXPERIMENTAL","model":"DIXON_COLES","probabilities":[.5,.3,.2]}}}
    assert ledger.capture(fixture,"b"*64,{},tmp_path,now)[0]=="CREATED"
    fixture["hybrid"]["1X2"]["probabilities"]=[.1,.2,.7]
    status,entry=ledger.capture(fixture,"b"*64,{},tmp_path,now)
    assert status=="EXISTS" and entry["payload"]["predictions"]["1X2"]["probabilities"]==[.5,.3,.2]
    assert ledger.capture(fixture,"b"*64,{},tmp_path,datetime(2026,12,9,19,tzinfo=timezone.utc))[0]=="KICKOFF_UNPROVEN_OR_PASSED"
    outcome={"fixture_id":"x","competition":"en.pl","date":"2026-12-09","ordered_teams":["A","B"],"status":"FINAL","regulation_verified":True,
             "source_receipts":["operator-test"],"observed_at":"2026-12-09T20:00:00+00:00","score":[2,0],"promotion":"NO_GO"}
    receipt=write_isolated(outcome,tmp_path/"evidence")
    path=tmp_path/"predictions"/(ledger.key_for("x")+".json")
    with pytest.raises(ValueError):ledger.settle(path,receipt["path"],tmp_path,now)
    status,_=ledger.settle(path,receipt["path"],tmp_path,datetime(2026,12,9,21,tzinfo=timezone.utc))
    assert status=="CREATED" and ledger.report(tmp_path)["settled"]==1
