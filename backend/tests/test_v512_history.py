import json
from datetime import date
import pytest
from app.jobs import v512_history as job

def test_catalog():
    assert len(job.CATALOG)==104
    assert sum(n for years in job.EXPECTED.values() for n,_ in years.values())==2077
    assert job.plan()["source_requests"]==0
    assert "2020-21/en.1.json" in job.CATALOG

def test_source_hash_and_zero_score(monkeypatch):
    path="2020-21/en.1.json"
    data=json.dumps({"name":"League","matches":[{"date":"2020-10-01","team1":"A","team2":"B","score":{"ft":[0,0]}}]}).encode()
    monkeypatch.setattr(job,"CATALOG",{path:job.git_blob(data)})
    report=job.parse_source(path,data,date(2026,12,8))
    assert report["rows"][0]["reported_score"]==[0,0]
    assert report["rows"][0]["final_confirmed"] is False
    with pytest.raises(ValueError,match="SOURCE_BLOB"):
        job.parse_source(path,data+b" ",date(2026,12,8))

def test_parquet_readback(tmp_path):
    rows=[{"score":0,"corners":None},{"score":2,"corners":0}]
    first=job.parquet(rows,tmp_path)
    assert first==job.parquet(rows,tmp_path)
    assert first["rows"]==2

def test_missing_partition_before_output(tmp_path):
    with pytest.raises(FileNotFoundError):
        job.convert(tmp_path/"missing",tmp_path/"output")
    assert not (tmp_path/"output").exists()

def test_collection_resume(monkeypatch,tmp_path):
    path="2020-21/en.1.json"
    data=json.dumps({"name":"League","matches":[{"date":"2020-10-01","team1":"A","team2":"B","score":{"ft":[1,0]}}]}).encode()
    monkeypatch.setattr(job,"CATALOG",{path:job.git_blob(data)})
    first=job.collect(tmp_path,max_files=1,fetch=lambda p:data)
    second=job.collect(tmp_path,max_files=1,fetch=lambda p:pytest.fail("unexpected fetch"))
    assert first["score_observations"]==second["score_observations"]==1
    assert second["source_requests"]==0


@pytest.mark.parametrize("score", [[0,0], {"ft":[0,0]}, [], {}, None])
def test_real_score_shapes(monkeypatch,score):
    path="2025-26/en.1.json"
    data=json.dumps({"name":"English Premier League 2025/26","matches":[
        {"date":"2025-08-16","team1":"Aston Villa FC","team2":"Newcastle United FC","score":score}]}).encode()
    monkeypatch.setattr(job,"CATALOG",{path:job.git_blob(data)})
    result=job.parse_source(path,data,date(2026,12,8))
    if score:
        assert result["rows"][0]["reported_score"]==[0,0]
        assert result["rows"][0]["regulation_verified"] is False
    else:
        assert result["scoreless"]==1 and not result["rows"]

def test_bad_score_does_not_abort_batch(monkeypatch,tmp_path):
    paths=["2020-21/en.1.json","2021-22/en.1.json"]
    blobs={p:json.dumps({"name":"League","matches":[
        {"date":p[:4]+"-10-01","team1":"A","team2":"B","score":v}]}).encode()
        for p,v in zip(paths,[[1,2,3],[0,0]])}
    monkeypatch.setattr(job,"CATALOG",{p:job.git_blob(v) for p,v in blobs.items()})
    result=job.collect(tmp_path,max_files=2,fetch=blobs.__getitem__)
    assert result["status"]=="PARTIAL"
    assert result["partitions"][0]["status"]=="BLOCKED"
    assert result["score_observations"]==1
