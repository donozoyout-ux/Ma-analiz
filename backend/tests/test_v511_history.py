from datetime import date
from unittest.mock import Mock
import pytest
from app.jobs import v511_history as job
from app.storage.r2 import InMemoryObjectStore

def test_inventory_read_only():
    store = InMemoryObjectStore()
    key = "season-bulk/openfootball/season=2024-2025/league=en.pl/data.parquet"
    store.put_parquet(key,[{"date":"2024-09-01","home_team":"A","away_team":"B","regulation":[1,0]}])
    before = store.list_objects()
    result = job.inventory(store)
    assert result["scopes"][0]["observed"]["score"] == 1
    assert result["scopes"][0]["missing_or_conflicting"]["corners"] == 1
    assert result["bucket_listed_bytes"] == before[0].size
    assert store.list_objects() == before
    assert job.inventory(store,max_reads=0)["status"] == "PARTIAL"

def test_plan():
    assert job.plan()["target"] == 50000
    assert job.plan()["provider_requests"] == 0

def test_openfootball_observation():
    row = {"date":"2020-09-01","team1":"A","team2":"B","score":{"ft":[0,0]}}
    result = job.openfootball_rows({"name":"League","matches":[row,row]},"en.pl",2020,"League","a"*40)
    assert len(result)==1 and result[0]["reported_score"]==[0,0]
    assert result[0]["final_confirmed"] is False
    with pytest.raises(ValueError,match="SCORE_CONFLICT"):
        job.openfootball_rows({"name":"League","matches":[row,{**row,"score":{"ft":[1,0]}}]},"en.pl",2020,"League","a"*40)

def test_bzzoiro_gate_before_network():
    p=Mock()
    with pytest.raises(ValueError,match="SOURCE_REVIEW"):
        job.bzzoiro_scores(p,"2","304",date(2026,12,7),{})
    assert not p.mock_calls
