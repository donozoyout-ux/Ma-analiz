"""Offline daily packages, pending fixtures, evidence and restart checks."""
from copy import deepcopy
from datetime import timedelta, datetime
from hashlib import sha256
from io import BytesIO
import json
from uuid import NAMESPACE_URL, uuid5

import pytest

from app.analysis.v6610_learning import training_rows, evaluate
from app.jobs import local_scheduler as scheduler, v6610_daily as job
from app.storage.daily_packages import extend
from app.storage.r2_daily import canonical, prepare, IST
from app.storage.r2_prediction_ledger import capture
from test_v6610_pipeline import NOW, state
from test_v66_archive_forecast import setup


@pytest.mark.parametrize("change", ["POSTPONED", "MOVED", "MISSING"])
def test_reschedule_keeps_forecast_and_does_not_stop_worker(monkeypatch, change):
    data, _, row = state()
    original = deepcopy(data["predictions"])
    row.update(status="NOT_STARTED", score=None)
    updated = dict(row)
    if change == "POSTPONED":
        updated["status"] = change
    if change == "MOVED":
        updated["kickoff_time"] = (NOW+timedelta(hours=3)).isoformat()
        updated["date"] = "2026-12-13"
    bulletins = [dict(day=day, matches=[updated] if day == updated["date"] and change != "MISSING" else [])
                 for day in ("2026-12-12", "2026-12-13")]
    monkeypatch.setattr(job, "collect", lambda *a, **kw: (bulletins, {"10": None}))
    for _ in range(2):
        job.refresh(data, None, None, NOW, pytest.fail, lambda: None)
    assert data["predictions"] == original
    assert sum(map(len, data["days"].values())) == 1
    assert evaluate(data, NOW, 7)["records"]["m"]["1X2"]["status"] == "insufficient"
    if change != "MISSING":
        assert "m" in data["schedule_changes"]


def test_pending_recheck_idempotent():
    data, _, row = state()
    now = NOW.astimezone(IST).replace(hour=3, minute=10)+timedelta(days=2)
    days = job.review_days(data, now.date())
    assert days == [row["date"]]
    jobs = job.due(now, data["days"], [], days)
    assert any(j.endswith("/review") for j in jobs)
    assert not job.due(now, data["days"], jobs, days)
    data["settlements"]["m"] = {}
    assert not job.review_days(data, now.date())


def test_training_requires_two_sources_and_prevents_leakage(monkeypatch):
    data, store, row = state()
    monkeypatch.setattr(job, "team_pair", lambda _: (1, 2))
    other = dict(league_id="de.bl1", season=row["season"], status="FINISHED", provider_match_id="op",
                 score=[3, 0], start_time=datetime.fromisoformat(row["kickoff_time"]))
    assert training_rows([], data, NOW) == []
    result, evidence = job.corroborate(store, row, [other], NOW)
    data.update(settlements={"m": result}, outcomes={"m": evidence})
    assert training_rows([], data, NOW-timedelta(seconds=1)) == []
    rows = training_rows([], data, NOW)
    assert rows[0]["regulation"] == (3, 0) and rows[0]["corners"] is None
    assert training_rows(rows, data, NOW) == rows
    evidence["score"] = [0, 0]
    with pytest.raises(ValueError, match="CONFLICT"):
        training_rows([], data, NOW)


def package():
    fixture, _, _ = setup()
    day = NOW.date()+timedelta(days=3)
    fixture.update(id=str(uuid5(NAMESPACE_URL, "ma-analiz/bzzoiro/match/10")), source="bzzoiro",
                   home_provider_team_id=1, away_provider_team_id=2, source_match_id="10", date=str(day),
                   kickoff_time=NOW.replace(day=15, hour=12).isoformat())
    bulletin = prepare(day, dict(day=str(day), matches=[fixture], failures=[], blocked_leagues=[]), NOW)
    forecast = dict(model="test", publishable=False, output={"1X2": [.5, .3, .2]},
                    archive_sha256=job.v6610.HISTORY_SHA, model_sha256="b"*64, evidence_observed_at=NOW.isoformat(),
                    bulletin_sha256=sha256(canonical(bulletin)).hexdigest(), teams=[{"id":"1"}, {"id":"2"}])
    saved = capture(job.InMemoryObjectStore(), fixture, forecast, now=NOW)[1]
    return dict(schema=1, bulletin=bulletin, predictions=[saved], publishable=False)


def load(doc, pin=None):
    class ReadOnly:
        def get_object(self, *, Bucket, Key):
            assert Bucket == "sdfgdsgdg" and Key == f"v6611/daily/2026-12-15/{pin}.json"
            return dict(ContentLength=len(raw), Body=BytesIO(raw))

    raw = canonical(doc)
    pin = pin or sha256(raw).hexdigest()
    base = dict(days={"2026-12-12":[]}, predictions={}, settlements={}, usage=dict(get=37, bytes=163072))
    return extend(ReadOnly(), base, {"2026-12-15":pin})


def test_packages_merge_after_restart_without_duplicates(tmp_path, monkeypatch):
    doc = package()
    batch = load(doc)
    assert batch["usage"]["get"] == 38
    monkeypatch.setattr(job.v6610, "batch", lambda: batch)
    path = tmp_path/"state.json"
    job.checkpoint(path, dict(days={}, predictions={}, settlements={}))
    restored = job.restore(tmp_path)
    job.checkpoint(path, restored)
    assert job.restore(tmp_path) == restored
    assert list(restored["predictions"].values()) == doc["predictions"]


def test_package_corruption_and_publishing_rejected():
    doc = package()
    with pytest.raises(ValueError, match="PACKAGE_HASH"):
        load(doc, "c"*64)
    doc["predictions"][0]["publishable"] = True
    with pytest.raises(ValueError, match="PACKAGE_PREDICTION"):
        load(doc)
    with pytest.raises(ValueError, match="PACKAGE_SCOPE"):
        load(package(), "../other")


def test_boot_history_and_quota(monkeypatch, tmp_path):
    info = dict(active=True, login=True, boot=NOW.isoformat(), code=0)
    monkeypatch.setattr(scheduler._CACHE, "get", lambda *args: info)
    folder = tmp_path/"runs"/"2026-12"
    folder.mkdir(parents=True)
    for t in (NOW-timedelta(hours=1), NOW+timedelta(minutes=5)):
        (folder/(t.strftime("%Y%m%dT%H%M%S")+".json")).write_text(json.dumps(
            dict(started=t.isoformat(), jobs=[], status="NOOP", seconds=1)))
        data = scheduler.monitor(tmp_path, 100)
        assert data["boot_resume_verified"] == (t > NOW)
    assert data["quota_limit"] == 100 and len(data["history"]) == 2
    info["code"] = 1
    assert scheduler.monitor(tmp_path, 100)["error"] == "Windows 1"


def test_undated_postponement_does_not_abort_collection():
    from app.jobs import v666_daily as daily

    class Provider:
        def list_events(self, **kwargs):
            return dict(count=1, next=None, results=[dict(event_date=None, status="postponed")])

    bulletins, refs = daily.collect(Provider(), NOW.date())
    assert len(bulletins) == 2 and not refs
    assert all(not b["matches"] for b in bulletins)


def test_task_failure_records_only_safe_error(monkeypatch, tmp_path):
    import local_tick
    from types import SimpleNamespace

    def fail(args, **kwargs):
        assert args[3:5] == ["daily_runtime.py", "tick"]
        return SimpleNamespace(returncode=1, stderr=b"private-content STATE_INTEGRITY")

    monkeypatch.setattr(local_tick.subprocess, "run", fail)
    assert local_tick.run(tmp_path, tmp_path/"credentials") == 1
    event, = scheduler.history(tmp_path)
    assert event["status"] == "ERROR" and event["error"] == "STATE_INTEGRITY"
    assert "private-content" not in next(tmp_path.rglob("*.json")).read_text()


def test_package_cannot_extend_blocked_league():
    doc = package()
    doc["bulletin"]["matches"][0]["league_id"] = "tr.1"
    with pytest.raises(ValueError, match="PACKAGE_LICENSE"):
        load(doc)
