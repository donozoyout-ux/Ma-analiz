"""Offline regression checks. No remote credentials, database or live scheduling."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
from types import SimpleNamespace

import httpx
import pytest
from filelock import Timeout
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.analysis.v6610_learning import evaluate, chronological, metrics
from app.api import v65_prediction as api
from app.jobs import v6610_daily as job
from app.storage import v6610 as remote
from app.storage.r2 import InMemoryObjectStore
from app.storage.r2_daily import canonical, IST
from app.storage.r2_prediction_ledger import write
from test_v66_archive_forecast import setup

NOW = datetime(2026, 12, 12, 22, 15, tzinfo=timezone.utc)


def state():
    p = dict(match_id="m", home_team="H", away_team="A", league="de.bl1", day="2026-12-12",
             created_at=(NOW-timedelta(hours=4)).isoformat(), kickoff=(NOW-timedelta(hours=3)).isoformat(),
             forecast=dict(model="trial", publishable=False, output={"1X2": [.7, .2, .1],
                           "OVER_2_5": [.6, .4], "BTTS": [.9, .1], "CORNERS_OVER_9.5": [.4, .6]}))
    row = dict(id="m", source_match_id="10", league_id="de.bl1", season="2026-2027", date=p["day"],
               home_team="H", away_team="A", home_provider_team_id=1, away_provider_team_id=2,
               kickoff_time=p["kickoff"], source_observed_at=(NOW-timedelta(minutes=5)).isoformat(),
               score=[3, 0], corners=[7, 5], status="FINISHED")
    store = InMemoryObjectStore()
    saved = write(store, "prediction", p)[1]
    return dict(days={p["day"]: [row]}, predictions={"m": saved}, settlements={}, usage={}), store, row


def test_istanbul_jobs_and_overnight():
    now = datetime(2026, 12, 12, tzinfo=IST)
    assert not job.due(now, {}, [])
    am = job.due(now+timedelta(minutes=5), {}, [])
    assert am == ["2026-12-12/bulletin"]
    morning = job.due(now+timedelta(hours=8), {}, am)
    assert morning == ["2026-12-12/fixtures"]
    report = job.due(now+timedelta(hours=23, minutes=55), {}, am+morning)
    assert report == ["2026-12-12/performance"]
    days = {"2026-12-12": [dict(status="NOT_STARTED", kickoff_time=(now+timedelta(hours=23)).isoformat())]}
    assert any(j.endswith("/prematch") for j in job.due(now+timedelta(hours=22), days, []))
    late = job.due(NOW, days, [])
    assert any(j.endswith("/results") for j in late)
    assert not job.due(NOW, days, late)


def test_lock_and_restart_safe_quota(tmp_path):
    request = httpx.Request("GET", "https://example.invalid")
    with job.exclusive(tmp_path):
        with pytest.raises(Timeout):
            with job.exclusive(tmp_path):
                pytest.fail()
        job.Quota(tmp_path, 1, lambda: NOW).reserve(request)
    with job.exclusive(tmp_path):
        with pytest.raises(RuntimeError, match="QUOTA"):
            job.Quota(tmp_path, 1, lambda: NOW).reserve(request)
        tomorrow = job.Quota(tmp_path, 2, lambda: NOW+timedelta(days=1))
        tomorrow.reserve(request)
        tomorrow.observe(httpx.Response(429))
        with pytest.raises(RuntimeError, match="QUOTA"):
            tomorrow.reserve(request)


def test_single_source_not_in_metrics():
    data, _, _ = state()
    for days in (7, 30, 90):
        result = evaluate(data, NOW, days)
        assert result["records"]["m"]["1X2"]["actual"] == 0
        assert result["records"]["m"]["1X2"]["status"] == "pending"
        for model in result["models"]:
            assert model["markets"]["1X2"]["accuracy"] is None
            assert model["markets"]["RED_CARDS_OVER_0.5"]["insufficient"] == 1
    assert evaluate(data, NOW+timedelta(days=9), 7)["predictions"] == 0


def test_independent_match_identity_and_scores(monkeypatch):
    data, store, row = state()
    monkeypatch.setattr(job, "team_pair", lambda _: (1, 2))
    other = dict(league_id="de.bl1", season=row["season"], status="FINISHED", provider_match_id="op",
                 score=[3, 0], start_time=datetime.fromisoformat(row["kickoff_time"]))
    assert job.corroborate(store, row, [dict(other, score=[0, 1])], NOW) is None
    assert job.corroborate(store, row, [other, other], NOW) is None
    data["settlements"]["m"], _ = job.corroborate(store, row, [other], NOW)
    result = evaluate(data, NOW, 30)
    assert {r["league"] for r in result["models"]} == {"all", "de.bl1"}
    market = result["models"][0]["markets"]
    assert market["1X2"]["correct"] == 1
    assert market["1X2"]["brier"] == pytest.approx(.14)
    assert market["OVER_2_5"]["incorrect"] == 1
    assert market["CORNERS_OVER_9.5"]["pending"] == 1
    assert market["1X2"]["ece"] == pytest.approx(.3)
    assert market["1X2"]["log_loss"] == pytest.approx(.35667494)
    row["score"] = [1, 3]
    with pytest.raises(ValueError, match="CONFLICT"):
        evaluate(data, NOW, 30)


def test_time_and_duplicate_guards():
    data, _, row = state()
    data["predictions"]["m"]["payload"]["created_at"] = row["kickoff_time"]
    with pytest.raises(ValueError, match="PREMATCH"):
        evaluate(data, NOW, 7)
    assert metrics([("pending", [.5,.5], None)])["brier"] is None


def test_temporal_training_and_holdout():
    _, _, examples = setup()
    rows = [dict(examples[0], date=str((NOW-timedelta(days=i)).date()), provider_match_id=i) for i in range(20)]
    report = chronological(rows)
    assert report["counts"] == {"train": 12, "validation": 4, "test": 4}
    assert report["validation_start"] < report["test_start"]
    assert not report["weights_changed"]
    rows[0]["regulation"] = [0, 9]
    changed = chronological(rows)
    assert changed["scores"]["validation"] == report["scores"]["validation"]
    assert changed["scores"]["test"]["1X2"] != report["scores"]["test"]["1X2"]


def test_remote_index_boot_and_corruption(monkeypatch):
    client = SimpleNamespace()
    files = {}
    for i in range(31):
        mid = f"00000000-0000-0000-0000-{i:012d}"
        p = state()[0]["predictions"]["m"]["payload"]
        p.update(match_id=mid)
        p["forecast"]["bulletin_sha256"] = "a"*64
        files[f"predictions/{mid}.json"] = canonical(write(InMemoryObjectStore(), "prediction", p)[1])
    for i, day in enumerate(("2026-12-12", "2026-12-13")):
        ids = [name.split("/")[1][:-5] for name in files if name.startswith("predictions/")] if not i else list(range(18))
        files[f"daily/{day}.json"] = canonical(dict(day=day, matches=[dict(id=n) for n in ids]))
        files[f"daily/{day}.parquet"] = b"parquet"
        files["evidence/"+("ab"[i]*64)+".json"] = b"{}"
    objects = [remote.Object(k, len(v), remote.digest(v)) for k,v in files.items()]
    listing = [dict(Key=o.key, Size=o.size) for o in objects]
    monkeypatch.setattr(remote, "INDEX_SHA", remote.digest(remote.index_bytes(objects)))
    client.list_objects_v2 = lambda **kwargs: dict(Contents=listing)
    blobs = {o.key: files[o.path] for o in objects}
    client.get_object = lambda Key, **kwargs: dict(ContentLength=len(blobs[Key]), Body=BytesIO(blobs[Key]))
    assert len(remote.load_batch(client)["predictions"]) == 31
    assert remote.load_batch(client)["usage"]["put"] == 0
    blobs[objects[0].key] = b"!"*objects[0].size
    with pytest.raises(ValueError, match="CONTENT_CONFLICT"):
        remote.load_batch(client)
    listing.pop()
    with pytest.raises(ValueError, match="INDEX_INTEGRITY"):
        remote.load_batch(client)


def test_web_experimental_only(monkeypatch):
    data, _, _ = state()
    monkeypatch.setattr(api, "enabled", lambda: True)
    monkeypatch.setattr(job, "web_state", lambda: data)
    class Fixed(datetime):
        @classmethod
        def now(cls, *args):
            return NOW
    monkeypatch.setattr(api, "datetime", Fixed)
    app = FastAPI()
    app.include_router(api.router)
    with TestClient(app) as client:
        result = client.get("/v6/daily/predictions?recent=true").json()
        assert result["status"] == "EXPERIMENTAL"
        assert not result["predictions"][0]["publishable"]
        assert client.get("/v6/daily/performance?days=7").json()["predictions"] == 1
        assert client.post("/v6/daily/predictions").status_code == 405


def test_restart_checkpoint(tmp_path, monkeypatch):
    data, _, _ = state()
    monkeypatch.setattr(remote, "batch", lambda: data)
    job.checkpoint(tmp_path/"state.json", data)
    (tmp_path/"state.partial").write_bytes(b"interrupted")
    assert job.restore(tmp_path) == data
    job.checkpoint(tmp_path/"state.json", dict(data, predictions={}))
    with pytest.raises(ValueError, match="FROZEN"):
        job.restore(tmp_path)



def test_report_tick_noop_and_cold_boot(tmp_path, monkeypatch):
    data, _, row = state()
    when = datetime(2026, 12, 12, 23, 55, tzinfo=IST)
    row.update(referee="Test", red_cards=[0, 0], yellow_cards=[1, 2], first_half_corners=[2, 3])
    data["completed"] = ["2026-12-12/bulletin", "2026-12-12/fixtures"]
    monkeypatch.setattr(remote, "enabled", lambda: True)
    monkeypatch.setattr(remote, "batch", lambda: data)
    monkeypatch.setattr(job, "clock", lambda: when)
    assert job.tick(tmp_path)["jobs"] == ["2026-12-12/performance"]
    reports = job.read_file(tmp_path/"2026-12-12-performance.json")
    assert [r["days"] for r in reports] == [7, 30, 90]
    monkeypatch.setattr(remote, "batch", lambda: pytest.fail("no cold reload for identical tick"))
    assert job.tick(tmp_path)["r2"]["get"] == 0


def test_resume_after_forecast_and_overnight(tmp_path, monkeypatch):
    fixture, bulletin, rows = setup()
    original = datetime.fromisoformat(bulletin["observed_at"])
    fixture.update(source="bzzoiro", home_provider_team_id=10001, away_provider_team_id=10002)
    bulletin["matches"][0].update(fixture)
    match = bulletin["matches"][0]
    data = dict(days={}, predictions={}, settlements={})
    monkeypatch.setattr(job, "clock", lambda: original)
    monkeypatch.setattr("app.jobs.v666_daily.clock", lambda: original)
    calls = []
    def collect(*args, close_previous):
        calls.append(close_previous)
        return [bulletin], {match["source_match_id"]: 42}
    monkeypatch.setattr(job, "collect", collect)
    def save():
        job.checkpoint(tmp_path/"state.json", data)
    def interrupt():
        save()
        raise TimeoutError
    with pytest.raises(TimeoutError):
        job.refresh(data, None, None, original, lambda: ({i: r for i,r in enumerate(rows)}, [], "b"*64), interrupt)
    data = job.read_file(tmp_path/"state.json")
    assert len(data["predictions"]) == 1
    first = canonical(data["predictions"])
    def never():
        pytest.fail("forecast recomputed")
    job.refresh(data, None, None, original, never, save)
    tomorrow = original + timedelta(days=1)
    monkeypatch.setattr(job, "clock", lambda: tomorrow)
    monkeypatch.setattr(job, "technical", lambda *_: dict(corners=[2, 5], red_cards=[0, 0],
                        first_half_corners=[0, 3], yellow_cards=[1, 1], referee="Test"))
    bulletin["matches"][0] = dict(match, status="FINISHED", score=[1, 0], source_observed_at=tomorrow.isoformat())
    job.refresh(data, None, SimpleNamespace(get_competition_window=lambda *_: []), tomorrow, never, save)
    assert calls[-1] and first == canonical(data["predictions"])
    assert data["days"][match["date"]][0]["corners"] == [2, 5]
    assert not data["settlements"]


def test_duplicate_snapshot_and_checksum(tmp_path):
    _, _, row = state()
    for _ in range(2):
        job.snapshot(tmp_path, row["date"], [row])
    folder = tmp_path/"snapshots"/row["date"]
    assert len(list(folder.iterdir())) == 2
    next(folder.glob("*.parquet")).write_bytes(b"bad")
    with pytest.raises(ValueError, match="SNAPSHOT_CORRUPTED"):
        job.snapshot(tmp_path, row["date"], [row])
