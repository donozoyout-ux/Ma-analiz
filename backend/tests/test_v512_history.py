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
