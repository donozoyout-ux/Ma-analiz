import pytest
from app.jobs import v514_history as job
from app.jobs.v512_history import git_blob
from app.jobs.dynamic_team_history import write_isolated
from pathlib import Path

def entry(data,season="2023-24"):
    return {"repo":"europe","revision":"a"*40,"path":"turkey/2023-24_tr1.txt","blob":git_blob(data),"season":season,"league":"tr.1","qualifier":False}

def test_formats_and_zero():
    data=("= Turkish Süper Lig 2023/24\nFri Aug 11 2023\n 21:00  A v B  0-0 (0-0)\n"
          "Sat Aug 12\n C  2-1 (1-0)  D\n").encode()
    rows,bad,_=job.parse(entry(data),data)
    assert len(rows)==2 and not bad
    assert rows[0]["reported_score"]==[0,0]

def test_wrong_season():
    data=b"= Belgium 2020/21\n"
    with pytest.raises(ValueError,match="HEADER"):
        job.parse(entry(data,"2021-22"),data)

def test_unknown_date_and_penalties():
    data=b"= League 2023/24\nFri Aug 11 2023\n A v B  1-1 5-4 pen\nSat Foo 12\n C v D  2-0\n"
    rows,bad,_=job.parse(entry(data),data)
    assert not rows and len(bad)>=2

def test_conflict_unresolved(tmp_path):
    obj={"promotion":"NO_GO","issues":[{"key":["tr.1","2023-2024","2023-08-11",["name","a"],["name","b"]],"conflicts":{"score":[[1,0],[2,0]]}}]}
    receipt=write_isolated(obj,tmp_path)
    result=job.conflict_review(Path(receipt["path"]))
    assert result["score_conflicts"]==1 and result["results"][0]["status"]=="UNRESOLVED"

def test_catalog_and_dry_run():
    assert len(job.CATALOG)>50
    assert job.plan()["source_requests"]==0
