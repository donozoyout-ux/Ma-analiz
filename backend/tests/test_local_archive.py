from datetime import datetime
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import local_archive as local


def test_manifest_mismatch(tmp_path):
    (tmp_path / "v573-transfer-manifest.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="MANIFEST_HASH_MISMATCH"):
        local.archive(tmp_path)


def test_local_contract_and_temporal_scope(monkeypatch):
    now = datetime.now(local.IST)
    target = dict(date="2025-05-21", league="es.1", home_team="H", away_team="A",
                  home_provider_team_id=1, away_provider_team_id=2)
    uid = uuid4()
    records = {uid: target}
    for day in range(15, 23):
        records[uuid4()] = dict(target, date=f"2025-05-{day}", regulation=(day, 0),
                                observed_at=now, technical_observed_at=now, corners=None,
                                first_half_corners=None, yellow_cards=(1, 0), red_cards=(0, 0))
    records[uid] = dict(records[next(reversed(records))], date=target["date"])
    monkeypatch.setattr(local, "archive", lambda root: (records, []))
    app = FastAPI()
    app.include_router(local.router(None))
    client = TestClient(app)
    endpoint = "/api/v1/local-archive/" + str(uid)
    response = client.get(endpoint)
    assert response.status_code == 200
    samples = response.json()["teams"][0]["samples"]
    assert samples["all-10"]["form"]["matches"] == 6
    assert samples["all-5"]["form"]["goals_for"] == 18
    assert samples["away-5"]["form"]["matches"] == 0
    metrics = samples["all-5"]["metrics"]
    assert metrics["Korner"]["average"] is None
    assert metrics["Kırmızı kart"]["average"] == 0
    assert client.post(endpoint).status_code == 405
    assert client.get("/api/v1/local-archive/" + str(uuid4())).status_code == 404
