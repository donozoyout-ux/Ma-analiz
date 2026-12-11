from app.jobs.v513_reconcile import Reconciler
from app.jobs.v511_inventory import observation

def add(m,source,score=(2,1),day="2024-08-01",corners=None,mid=None):
    row={"league":"pt.1","season":"2024-2025","date":day,"home_team":"A","away_team":"B",
         "reported_score":list(score),"corners":corners}
    if mid:
        row.update(provider="bzzoiro",provider_match_id=mid,home_provider_team_id=1,away_provider_team_id=2)
    key,values,identity=observation(row,"pt.1","2024-2025","bzzoiro" if mid else "season-bulk")
    m.add(key,values,identity,row,source,source)

def test_exact_alias_and_technical_join():
    m=Reconciler()
    add(m,"openfootball")
    add(m,"bzzoiro",corners=[0,3],mid="5")
    rows,issues,c,_=m.finish()
    assert len(rows)==1 and not issues
    assert rows[0]["home_corners"]==0
    assert rows[0]["regulation_verified"] is False
    assert c["duplicate_fixture_rows"]==1

def test_score_conflict():
    m=Reconciler()
    add(m,"openfootball")
    add(m,"bzzoiro",score=(1,1),mid="5")
    rows,issues,c,_=m.finish()
    assert not rows and len(issues)==1 and c["score_conflicts"]==1

def test_date_conflict():
    m=Reconciler()
    add(m,"openfootball")
    add(m,"bzzoiro",day="2024-08-02",mid="5")
    rows,issues,c,_=m.finish()
    assert not rows and len(issues)==2

def test_technical_conflict_and_missing():
    m=Reconciler()
    add(m,"openfootball",corners=[1,3])
    add(m,"r2:matches",corners=[2,3])
    rows,issues,c,_=m.finish()
    assert not rows and c["technical_conflicts"]==1
    m=Reconciler()
    add(m,"openfootball")
    rows,issues,c,_=m.finish()
    assert rows[0]["home_corners"] is None and c["missing_corners"]==1

def test_r2_overlap():
    m=Reconciler()
    add(m,"openfootball")
    add(m,"r2:matches")
    rows,issues,c,_=m.finish()
    assert len(rows)==1 and c["local_r2_overlap"]==1
    assert rows[0]["candidate_new_to_r2"] is False
