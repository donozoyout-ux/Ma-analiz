from app.jobs.v6_preview import metrics,create_app
from fastapi.testclient import TestClient

def test_missing_and_zero():
    result=metrics({"red_cards":{"sample_size":5,"average":0,"total":0}})
    assert result["red_cards"]=={"average":0,"matches":5,"total":0}
    assert result["corners_for"] is None

def test_only_preview_get():
    client=TestClient(create_app({"production":"NO_GO"},[]))
    assert client.get("/api/v1/v6-preview").json()=={"summary":{"production":"NO_GO"},"fixtures":[]}
    assert client.post("/api/v1/v6-preview").status_code==405
    assert client.get("/api/v1/matches").status_code==404


def test_translated_name_preserves_archive_identity():
    import json
    from datetime import date
    from app.jobs import v6_preview as job
    row={"league":"pt.1","season":"2026-2027","date":"2026-10-01",
         "home_team":"Benfica","away_team":"Other","home_identity":json.dumps(["name","benfica"]),
         "away_identity":json.dumps(["name","other"]),"home_score":2,"away_score":0,
         "sources":["openfootball"],"receipts":["proof"],"promotion":"NO_GO",
         "independent_final_verified":False,"regulation_verified":False,
         "field_evidence_json":json.dumps({f:[] for f in job.ready.FIELDS}),
         **{s+"_"+f:None for f in job.ev.TECH for s in ("home","away")}}
    row.update(home_red_cards=0,away_red_cards=0)
    original=dict(row);key=job.ready.archive_key(row)
    assert job.team_rows([row],"pt.1","Benfica Lissabon",37)==[row]
    p=job.profile([row],"pt.1","Benfica Lissabon",job.ready.cutoff_at(date(2026,12,9)),37)
    assert p["windows"]["5"]["matches"]==1
    assert p["technical"]["windows"]["5"]["metrics"]["red_cards"]["average"]==0
    assert p["strict_eligible"]==0
    assert row==original and job.ready.archive_key(row)==key
