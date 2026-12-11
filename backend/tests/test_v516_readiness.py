from datetime import date,timedelta
import json
import pytest
from app.jobs import v516_readiness as job, v512_history as prev
from app.analysis.r2_match_analysis import cutoff_at

def row(i=0,missing=False):
    d=date(2024,8,1)+timedelta(days=i)
    r={"league":"en.pl","season":"2024-2025","date":d.isoformat(),
       "home_team":"Arsenal FC" if i%2==0 else "Chelsea FC",
       "away_team":"Chelsea FC" if i%2==0 else "Arsenal FC",
       "home_identity":json.dumps(["bzzoiro",18 if i%2==0 else 13]),
       "away_identity":json.dumps(["bzzoiro",13 if i%2==0 else 18]),
       "home_score":2 if i%2==0 else 0,"away_score":0 if i%2==0 else 2,
       "sources":["openfootball"],"receipts":["evidence"],"promotion":"NO_GO",
       "independent_final_verified":False,"regulation_verified":False}
    for f in job.FIELDS[1:]:
        r["home_"+f]=None if missing else 0
        r["away_"+f]=None if missing else 2
    return r

def test_reader_rehearsal_and_windows(tmp_path):
    rows=[row(i,missing=i==19) for i in range(20)]
    rec=prev.parquet(rows,tmp_path)
    key="staging/v515/season=2024-2025/league=en.pl/"+rec["sha256"]+".parquet"
    store,transfer=job.rehearsal({key:rec})
    assert transfer["simulated_creates"]==1 and transfer["repeat_creates"]==0
    data=job.IsolatedReader(store,{key:rec}).read("en.pl","2024-2025")
    assert all(x["regulation"] is None and x["observed_at"] is None for x in data)
    result=job.preview(data,"Arsenal",cutoff_at(date(2024,9,1)))
    for n in (5,10,20):
        w=result["windows"][str(n)]
        assert w["matches"]==n and w["wins"]==n
        tech=result["technical_windows"][str(n)]
        assert tech["corners_for"]["sample_size"]==n-1
        assert tech["yellow_cards"]["missing"]==1
    assert result["historical_eligible"]==0 and not result["publishable"]

def test_cutoff_and_insufficient():
    r=row()
    r.update(id="1",reported_score=[2,0],regulation=None,observed_at=None,technical_observed_at=None,
             home_provider_team_id=18,away_provider_team_id=13)
    result=job.preview([r],"Arsenal",cutoff_at(date(2024,8,1)))
    assert result["windows"]["5"]["matches"]==0

def test_invalid_verification_and_missing_pair():
    r=row();r["regulation_verified"]=True
    with pytest.raises(ValueError,match="VERIFICATION"): job.archive_key(r)
    r=row();r["away_corners"]=None
    with pytest.raises(ValueError,match="FIELD"): job.archive_key(r)

def test_reader_corruption(tmp_path):
    rec=prev.parquet([row()],tmp_path)
    key="staging/v515/season=2024-2025/league=en.pl/"+rec["sha256"]+".parquet"
    store,_=job.rehearsal({key:rec})
    store.put_object(key,b"bad",content_type="application/octet-stream")
    with pytest.raises(ValueError,match="READER_HASH"): job.IsolatedReader(store,{key:rec}).read("en.pl","2024-2025")

def test_classify():
    result=job.classify({"parse_issues":[{"repo":"europe","path":"a","reason":"UNSCORED_FIXTURE"},
        {"repo":"europe","path":"a","reason":"DATE_UNVERIFIED"}],
        "source_reports":[{"status":"PARTIAL"}],"prior_issues":[],"issues":[]})
    assert result["row_categories"]=={"MISSING_SOURCE_SCORE":1,"DATE_EVIDENCE_MISSING":1}
