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
def test_production_archive_preserves_zero_and_suppresses_missing(tmp_path):
    from datetime import date

    from app.archive.v6_production import merge, project
    from app.archive.v6_snapshot import SnapshotRepository, local_reader
    from app.archive.v6_snapshot_analysis import FixtureSnapshot
    from app.jobs.v6_model_snapshot import build

    common = {"league": "de.bl1", "season": "2025-2026", "date": "2026-04-12",
              "home_team": "Hamburger SV", "away_team": "FC Schalke 04"}
    provider = project({**common, "regulation": (0, 0), "red_cards": (0, 0),
                        "provider_match_id": "8", "source_licence": "bzzoiro"}, "BZZOIRO")
    candidate = project({**common, "home_score": 0, "away_score": 0}, "CC0_PACKAGE")
    rows, duplicates, conflicts = merge([provider, candidate])
    assert rows == [provider]
    assert (duplicates, conflicts) == (1, 0)
    assert "home_red_cards" not in candidate
    assert merge([provider, {**candidate, "home_score": 1}]) == ([], 1, 1)

    day = date(2026, 4, 13)
    release = build(tmp_path, rows, {}, day, days=1)
    repo = SnapshotRepository(local_reader(tmp_path), release["manifest_sha256"])
    fixture = {"date": "2026-04-13", "competition": "de.bl1",
               "teams": [{"team": common["home_team"]}, {"team": common["away_team"]}]}
    result = FixtureSnapshot(repo, day, fixture).public()
    team = result["teams"][0]
    assert team["status"] == "INSUFFICIENT_DATA"
    assert team["windows"]["5"]["matches"] == 1
    metrics = team["technical"]["windows"]["5"]["metrics"]
    assert metrics["red_cards"] == {"average": 0, "matches": 1, "total": 0}
    assert metrics["corners_for"] is None
    assert all(model["probabilities"] is None for model in result["hybrid"].values())


def test_production_release_gate(monkeypatch):
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from app.api import v6_preview
    from app.main import app

    settings = SimpleNamespace(app_env="production", auto_retention_delete_enabled=False,
                               operational_delete_enabled=False)
    monkeypatch.setattr(v6_preview, "get_settings", lambda: settings)
    monkeypatch.setenv("MA_ANALIZ_WEB_READ_ONLY", "true")
    monkeypatch.delenv("V6_READ_ONLY_ENABLED", raising=False)
    with TestClient(app) as client:
        assert client.get("/api/v1/v6-preview").status_code == 404
        monkeypatch.setenv("V6_READ_ONLY_ENABLED", "1")
        settings.operational_delete_enabled = True
        assert client.get("/api/v1/v6-preview").json() == {"detail": "V6_READ_ONLY_GUARDS_UNSAFE"}
        settings.operational_delete_enabled = False
        monkeypatch.delenv("V6_ANALYSIS_SNAPSHOT_SHA256", raising=False)
        monkeypatch.delenv("V6_ANALYSIS_SNAPSHOT_CHANNEL", raising=False)
        monkeypatch.setattr(v6_preview, "_bulletins", v6_preview.BoundedWork("test-v6-bulletin", 1, 2))
        fixture = {"id": "fixture", "competition": "de.bl1", "teams": [{"team": "a"}, {"team": "b"}]}
        monkeypatch.setattr(v6_preview, "bulletin", lambda day, now: ([fixture], [], {"status": "AVAILABLE"}))
        feed = client.get("/api/v1/v6-preview")
        assert feed.status_code == 200
        assert feed.json()["fixtures"] == [fixture]
        assert feed.json()["summary"]["status"] == "V6_BULLETIN_READY"
        blocked = client.get("/api/v1/v6-preview", params={"fixture_id": "fixture"})
        assert blocked.status_code == 503
        assert blocked.json() == {"detail": "V6_R2_UNAVAILABLE"}
        assert client.post("/api/v1/v6-preview").status_code == 405
