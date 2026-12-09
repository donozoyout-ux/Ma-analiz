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


def test_lifecycle_and_reviewed_alias(tmp_path):
    from datetime import datetime, timezone
    store = InMemoryObjectStore()
    base = {"league_id":"en.pl","season":"2024-2025","home_team":"Arsenal FC",
            "away_team":"Chelsea FC","start_time":datetime(2024,9,1,20,tzinfo=timezone.utc),
            "provider":"openligadb","provider_match_id":"17"}
    suffix="/season=2024-2025/league=en.pl/date=2024-09-01/"
    store.put_parquet("matches"+suffix+"a.parquet",[base])
    store.put_parquet("results"+suffix+"b.parquet",[{**base,"home_score":0,"away_score":0}])
    store.put_parquet("statistics"+suffix+"c.parquet",[{**base,"name":"Corner Kicks","period":"FT","home_value":5.0,"away_value":0.0}])
    store.put_parquet("season-bulk"+suffix+"d.parquet",[{"date":"2024-09-01","home_team":"Arsenal","away_team":"Chelsea","regulation":[0,0]}])
    result=job.inventory(store)
    assert result["status"]=="LISTED_AND_SCANNED"
    assert result["scopes"][0]["candidate_matches"]==1
    assert result["scopes"][0]["observed"]["corners"]==1
    assert result["duplicate_fixture_rows"]==1


def test_bad_row_does_not_discard_good_rows():
    store=InMemoryObjectStore()
    store.put_parquet("matches/season=2024-2025/league=en.pl/a.parquet",[
        {"date":"2024-09-01","home_team":"A","away_team":"B","home_score":1,"away_score":0},
        {"date":None,"home_team":"C","away_team":"D","home_score":2,"away_score":0}])
    result=job.inventory(store)
    assert result["status"]=="PARTIAL"
    assert len(result["row_errors"])==1
    assert result["scopes"][0]["candidate_matches"]==1


def test_conflicting_source_identity():
    store=InMemoryObjectStore()
    store.put_parquet("matches/season=2024-2025/league=en.pl/a.parquet",[
        {"date":"2024-09-01","home_team":"A","away_team":"B","provider":"x","provider_match_id":"1","home_score":1,"away_score":0},
        {"date":"2024-09-02","home_team":"A","away_team":"B","provider":"x","provider_match_id":"1","home_score":1,"away_score":0}])
    result=job.inventory(store)
    assert len(result["identity_conflicts"])==1
    assert result["scopes"][0]["observed"]["score"]==0


def test_statistics_not_score_and_nonintegral_missing():
    from app.jobs.v511_inventory import observation
    row={"date":"2024-09-01","home_team":"A","away_team":"B","name":"Corner Kicks",
         "period":"FT","home_value":1.5,"away_value":2.0,"home_score":3,"away_score":0}
    _,values,_=observation(row,"en.pl","2024-2025","statistics")
    assert values=={"corners":None}
