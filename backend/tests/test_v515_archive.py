import json
from app.jobs import v515_archive as job, v514_history as txt, v512_history as prev

def row(home="Arsenal FC",away="Chelsea FC",score=(1,0)):
    return {"league":"en.pl","season":"2024-2025","date":"2024-08-17","home_team":home,"away_team":away,
            "home_identity":json.dumps(["bzzoiro",18]),"away_identity":json.dumps(["bzzoiro",13]),
            "home_score":score[0],"away_score":score[1],"home_corners":0,"away_corners":3,
            "sources":["r2:bzzoiro"],"receipts":["old"]}

def new(home="Arsenal",away="Chelsea",score=(1,0)):
    return {"league":"en.pl","season":"2024-2025","date":"2024-08-17","home_team":home,"away_team":away,
            "reported_score":list(score),"source_url":"https://example.test/source","source_line":1,"source_blob":"a"*40}

def test_exact_reviewed_identity():
    rows,issues,c,_=job.reconcile([row()],[new()],[])
    assert len(rows)==1 and not issues and c["duplicate_rows"]==1
    assert rows[0]["home_corners"]==0

def test_conflicting_score_held():
    rows,issues,c,_=job.reconcile([row()],[new(score=(2,0))],[])
    assert not rows and c["score_conflicts"]==1

def test_preserve_prior_quarantine():
    k=["en.pl","2024-2025","2024-08-17",["bzzoiro",18],["bzzoiro",13]]
    rows,issues,c,_=job.reconcile([], [new()], [{"key":k}])
    assert not rows and c["held_identity_or_prior_conflict"]==1

def test_alias_hint_only():
    a=row("Arsenal FC","Chelsea FC")
    n=new("Arsénal","Chelsea")
    rows,issues,c,_=job.reconcile([a],[n],[])
    assert len(rows)==1 and c["held_identity_or_prior_conflict"]==1

def test_txt_single_space_and_special():
    data=b"= League 2026/27\nFri Aug 7 2026\n A v B 3-0\n C v D 1-1 4-3 pen.\n E v F\n"
    entry={"repo":"belgium","revision":"a"*40,"path":"2026-27/be1.txt","blob":prev.git_blob(data),"season":"2026-27","league":"be.1","qualifier":False}
    rows,bad,_=txt.parse(entry,data)
    assert len(rows)==1 and rows[0]["reported_score"]==[3,0]
    assert {x["reason"] for x in bad}=={"SPECIAL_RESULT_REVIEW","UNSCORED_FIXTURE"}
