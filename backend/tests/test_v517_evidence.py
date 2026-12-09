from app.jobs import v517_evidence as job
from app.jobs.v516_readiness import cutoff_at
from datetime import date
import json

def row():
    return {"league":"pt.1","season":"2024-2025","date":"2024-08-01","home_team":"Benfica","away_team":"Other",
            "home_identity":json.dumps(["bzzoiro",37]),"away_identity":json.dumps(["bzzoiro",999]),
            "home_score":2,"away_score":0,"sources":["bzzoiro"],"receipts":["proof"],"promotion":"NO_GO",
            "independent_final_verified":False,"regulation_verified":False,
            **{s+"_"+f:None for f in job.TECH for s in ("home","away")}}

def test_separate_observation_and_no_invention():
    r=row();r.update(home_corners=0,away_corners=3)
    original={**r,"provider_match_id":"42","kickoff_utc":"2024-08-01T18:00:00+00:00",
              "observed_at":"2026-12-08T12:00:00+00:00","technical_observed_at":"2026-12-08T13:00:00+00:00"}
    rows,c=job.recover([r],{job.ready.archive_key(r):[(original,"a"*64)]})
    assert c["score_observed"]==1 and c["corners_observed"]==1
    assert rows[0]["score_observed_at"]!=rows[0]["corners_observed_at"]
    assert rows[0]["yellow_cards_observed_at"] is None
    assert job.safe_profile(rows,"pt.1","Benfica",cutoff_at(date(2026,12,9)))["strict"]["coverage"]["eligible"]==0

def test_missing_technical_stamp():
    r=row();r.update(home_corners=0,away_corners=3)
    original={**r,"provider_match_id":"42","kickoff_utc":"2024-08-01T18:00:00+00:00","observed_at":"2026-12-08T12:00:00+00:00"}
    rows,c=job.recover([r],{job.ready.archive_key(r):[(original,"a"*64)]})
    assert c["corners_observed"]==0

def test_bulletin_dedup_and_unknown_domestic():
    r=row();r["field_evidence_json"]=json.dumps({"score":[{"provider":"bzzoiro","provider_match_id":"42"}]})
    f={"id":"f","date":"2026-12-09","league_id":"pt.1","home_team":"Benfica","away_team":"Other"}
    out=job.bulletin_plan([r],{"matches":[f,f]},budget=1)
    assert out["missing_match_candidates"]==1 and len(out["planned_direct_stats"])==1
    assert job.bulletin_plan([r],{"matches":[{**f,"league_id":"uefa.cl"}]})["identity_discovery_required"]==0

def test_cutoff_excludes_same_day():
    r=row();r["field_evidence_json"]="{}"
    assert job.safe_profile([r],"pt.1","Benfica",cutoff_at(date(2024,8,1)))["preview"]["coverage"]["eligible"]==0
