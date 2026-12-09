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
