import json
import pytest
from app.jobs import v518_technical as job, v517_evidence as ev
def row():
    return {"league":"pt.1","season":"2024-2025","date":"2024-08-01","home_team":"Benfica","away_team":"Other",
            "home_identity":json.dumps(["bzzoiro",37]),"away_identity":json.dumps(["bzzoiro",999]),
            "home_score":2,"away_score":0,"sources":["bzzoiro"],"receipts":["proof"],"promotion":"NO_GO",
            "independent_final_verified":False,"regulation_verified":False,
            **{s+"_"+f:None for f in job.TECH for s in ("home","away")}}

def test_first_half_mapping():
    r=row();r.update(home_first_half_corners=0,away_first_half_corners=2)
    original={**r,"provider_match_id":"42","kickoff_utc":"2024-08-01T18:00:00+00:00",
              "observed_at":"2026-12-08T12:00:00+00:00","technical_observed_at":"2026-12-08T13:00:00+00:00",
              "first_half_home_corners":0,"first_half_away_corners":2}
    rows,c=ev.recover([r],{job.ready.archive_key(r):[(original,"a"*64)]})
    assert c["first_half_corners_observed"]==1
    assert rows[0]["first_half_corners_observed_at"]=="2026-12-08T13:00:00+00:00"

def test_persistent_budget(tmp_path):
    with job.Budget(tmp_path,2) as b: assert b.reserve()==1
    with job.Budget(tmp_path,2) as b:
        assert b.reserve()==2
        with pytest.raises(ValueError,match="BUDGET"): b.reserve()

def test_lock(tmp_path):
    with job.Budget(tmp_path,2):
        with pytest.raises(FileExistsError):
            with job.Budget(tmp_path,2): pass
