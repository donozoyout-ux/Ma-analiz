import json
from app.analysis.local_rating import poisson,replay,eligible_at,token

def row(day,score):
    return {"date":day,"league":"de.bl1","home_identity":json.dumps(["bzzoiro",1]),"away_identity":json.dumps(["bzzoiro",2]),"home_team":"A","away_team":"B","home_score":score[0],"away_score":score[1]}

def test_poisson():
    p=poisson(1.5,1.5)
    assert abs(sum(p["probabilities"])-1)<1e-10
    assert abs(p["probabilities"][0]-p["probabilities"][2])<1e-10

def test_day_batch_and_future():
    rows=[row("2026-01-01",(2,0)),row("2026-01-01",(0,2)),row("2026-01-02",(7,0))]
    a,_=replay(rows,"2026-01-02");b,_=replay(list(reversed(rows)),"2026-01-02")
    assert dict(a.rating)==dict(b.rating) and a.count[token(rows[0],"home")]==2

def test_strict_no_evidence():
    rows=[row("2026-01-01",(2,0))]
    model,report=replay(rows,"2026-02-01",strict=True)
    assert report["trained"]==0 and report["evaluated"]==0 and not model.count
