import json
import pytest
from datetime import date
from app.jobs import v519_bulletin_history as job

def row():
    return {"league":"en.pl","season":"2026-2027","date":"2026-11-01","home_team":"Arsenal","away_team":"Chelsea",
            "home_identity":'["bzzoiro", 18]',"away_identity":'["bzzoiro", 13]',
            "home_score":2,"away_score":0,"field_evidence_json":json.dumps({f:[] for f in ("score",*job.TECH)}),
            **{s+"_"+f:None for f in job.TECH for s in ("home","away")}}

def test_slots_and_cup_candidate():
    f={"id":"x","league_id":"uefa.cl","date":"2026-12-09","home_team":"Arsenal","away_team":"Chelsea"}
    slots,targets,review=job.coverage([row()],{"matches":[f]})
    assert len(slots)==2 and len(targets)==2 and not review
    assert slots[0]["status"]=="DOMESTIC_CANDIDATE_REVIEW" and slots[0]["history_count"]==1

def test_unknown_team_reported():
    f={"id":"x","league_id":"uefa.cl","date":"2026-12-09","home_team":"Unknown","away_team":"Chelsea"}
    slots,targets,review=job.coverage([row()],{"matches":[f]})
    assert len(review)==1

def test_merge_zero_and_conflict():
    r=row()
    proof={"observed_at":"2026-12-09T10:00:00+00:00"}
    out,n,bad=job.merge_metrics(r,{"red_cards":(0,0)},proof)
    assert n==1 and not bad and out["home_red_cards"]==0
    again,n,bad=job.merge_metrics(out,{"red_cards":(1,0)},proof)
    assert n==0 and bad==["red_cards"] and again["home_red_cards"]==0

def test_event_scope():
    raw={"id":4,"league_id":1,"season_id":1058,"status":"finished","home_team":"Arsenal","away_team":"Chelsea",
         "home_team_id":18,"away_team_id":13,"event_date":"2026-11-01T12:00:00+00:00","home_score":2,"away_score":0}
    k,mid,score,_=job.normalized_event(raw,"en.pl","2026-2027","18",date(2026,12,9))
    assert mid=="4" and score==(2,0)
    with pytest.raises(ValueError,match="TEAM"):job.normalized_event(raw,"en.pl","2026-2027","999",date(2026,12,9))
