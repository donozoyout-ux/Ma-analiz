from datetime import date, timedelta
from hashlib import sha256
import json

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from app.jobs import v666_daily as daily
from app.jobs import v666_preflight as preflight
from app.providers.bzzoiro import BzzoiroProvider
from app.storage.r2_persistent_store import PersistentObjectStore
from app.storage.r2_prediction_ledger import entries
from test_v66_archive_forecast import setup, NOW


class Feed:
    base_url = "https://example.invalid/"
    enrich_from_statistics = staticmethod(BzzoiroProvider.enrich_from_statistics)

    def list_events(self, *, league_id, date_from, date_to, limit):
        assert league_id != "11"
        row = dict(id=42, league_id=5, season_id=1091, home_team="Offline H",
                   away_team="Offline A", home_team_id=10001, away_team_id=10002,
                   status="notstarted", event_date="2026-12-11T21:00:00Z")
        rows = [row] if league_id == "5" else []
        return dict(results=rows, count=len(rows), next=None)

    def get_event_statistics(self, mid):
        return dict(event_id=42, stats={"home": {"corner_kicks": 0, "yellow_cards": 2},
                                       "away": {"corner_kicks": 4},
                                       "first_half": {"home": {"corner_kicks": 0},
                                                      "away": {"corner_kicks": 1}}})

    def get_referee(self, rid):
        return dict(id=rid, name="Test")


def test_window_and_license():
    (today, tomorrow), _ = daily.collect(Feed(), date(2026, 12, 12))
    assert not tomorrow["matches"]
    assert today["blocked_leagues"][0]["league_id"] == "tr.1"
    row, = today["matches"]
    assert row["home_provider_team_id"] == 10001
    assert row["date"] == today["day"] and row["status"] == "NOT_STARTED"


def test_technical_nulls_zero_parquet_and_identity():
    result = daily.technical(Feed(), "42", 1)
    assert result == dict(corners=[0, 4], first_half_corners=[0, 1], red_cards=None,
                          yellow_cards=[2, None], referee_id=1, referee="Test")
    with pytest.raises(ValueError, match="STATS_ID"):
        daily.technical(Feed(), "99", None)
    row = dict(result, source_match_id="42")
    table = pq.read_table(pa.BufferReader(daily.parquet([row])))
    assert table.to_pylist()[0]["yellow_cards"] == [2, None]
    with pytest.raises(ValueError, match="DUPLICATE_EVENT"):
        daily.parquet([row, row])


def test_prediction_replay_and_later_result(tmp_path, monkeypatch):
    _, bulletin, rows = setup()
    monkeypatch.setattr(daily, "clock", lambda: NOW)
    match = bulletin["matches"][0]
    match.update(source="bzzoiro", home_provider_team_id=10001, away_provider_team_id=10002)
    store = PersistentObjectStore(tmp_path)
    first = daily.predict(store, bulletin, rows)
    forecast = first[0]["payload"]["forecast"]
    assert forecast["teams"][0]["elo"] > forecast["teams"][1]["elo"]
    assert forecast["teams"][0]["form"]["5"]["wins"] == 5
    assert forecast["teams"][0]["form"]["20"]["played"] == 8
    match.update(status="FINISHED", score=[1, 0], source_observed_at=(NOW+timedelta(hours=9)).isoformat(),
                 corners=[5, 6], yellow_cards=None, red_cards=[0, None])
    assert daily.predict(PersistentObjectStore(tmp_path), bulletin, rows) == first
    metrics = daily.provisional([match], first)
    assert metrics["1X2"]["accuracy"] == 1 and len(metrics) == 4
    assert not list(entries(store, "settlement"))
    match["home_provider_team_id"] = 999
    with pytest.raises(ValueError, match="IDENTITY"):
        daily.predict(store, bulletin, rows)


def test_storage_and_collision(tmp_path):
    path = tmp_path/"day.json"
    daily.persist(path, b"one")
    daily.persist(path, b"one")
    path.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="CORRUPT"):
        daily.persist(path, b"two")

    class Remote:
        objects = []

        def list_objects_bounded(self, prefix, limit):
            return self.objects

    remote = Remote()
    plan = daily.upload_plan(remote, {"x": b"123"})
    assert plan["bytes"] == 3 and plan["estimated_put"] == 1 and not plan["writes"]
    remote.objects = [type("Object", (), {"key": plan["files"][0]["key"]})]
    with pytest.raises(ValueError, match="REMOTE_KEY_EXISTS"):
        daily.upload_plan(remote, {"x": b"123"})


def test_remote_recovery_pin_and_corruption(tmp_path, monkeypatch):
    entry = dict(league="x", season="y", sha256=sha256(b"abc").hexdigest(),
                 size_bytes=3, row_count=1, policy="p", quarantined_rows=2,
                 r2_key="data", r2_manifest_key="manifest")
    body = json.dumps({"entries": [entry]}).encode()
    (tmp_path/"v581-recovered-manifest.json").write_bytes(body)
    pin = sha256(body).hexdigest()
    monkeypatch.setattr(preflight, "RECOVERY", pin)

    class Remote:
        data = b"abc"

        def get_object_bounded(self, key, limit):
            if key == "data":
                return self.data
            return json.dumps(dict(entry, provider="bzzoiro", key="data",
                                   source_manifest_sha256=pin)).encode()

    remote = Remote()
    local = [dict(entry, row_count=3)]
    assert daily.check_remote(remote, local, tmp_path)[0]["row_count"] == 1
    remote.data = b"xyz"
    with pytest.raises(ValueError, match="REMOTE_PARQUET_CONFLICT"):
        daily.check_remote(remote, local, tmp_path)


def test_full_isolated_rerun(tmp_path, monkeypatch):
    from app.jobs import v666_verify
    _, _, rows = setup()
    history = dict(enumerate(rows))

    class Source(Feed):
        ended = False
        stats_calls = 0

        def list_events(self, **kwargs):
            page = super().list_events(**kwargs)
            for row in page["results"]:
                row.update(event_date="2026-12-12T11:00:00Z", referee_id=3)
                if self.ended:
                    row.update(status="finished", home_score=2, away_score=1)
            return page

        def get_event_statistics(self, mid):
            self.stats_calls += 1
            result = super().get_event_statistics(mid)
            if self.stats_calls == 2:
                result["stats"]["away"]["yellow_cards"] = 1
                for side in daily.SIDES:
                    result["stats"][side]["red_cards"] = 0
            return result

        def quota_status(self):
            return {"daily_request_count": 0}

    class ReadOnly:
        def list_objects_bounded(self, prefix, limit):
            return []

    source = Source()
    root = tmp_path/"store"
    archive = tmp_path/"history"
    monkeypatch.setattr(daily, "verified_local", lambda path: (history, []))
    monkeypatch.setattr(v666_verify, "verified_local", daily.verified_local)
    monkeypatch.setattr(daily, "check_remote", lambda *_: [])
    monkeypatch.setattr(daily, "clock", lambda: NOW + timedelta(hours=5 if source.ended else 0))
    for ended in (False, True, True, True):
        source.ended = ended
        report = daily.run(source, ReadOnly(), archive, root)
        daily.persist(root/"report.json", daily.canonical(report))
        assert report["days"][0]["predictions"] == 1
        assert bool(report["days"][0]["provisional"]) == ended
        assert v666_verify.verify(root, archive)["replayed"] == 1
    # On the first post-midnight run the prior day is included if still open.
    monkeypatch.setattr(daily, "clock", lambda: NOW + timedelta(days=1))
    previous = root/"daily/2026-12-12.json"
    snapshot = json.loads(previous.read_bytes())
    snapshot["matches"][0].update(status="2ND_HALF")
    daily.persist(previous, daily.canonical(snapshot))
    closed = daily.run(source, ReadOnly(), archive, root)
    assert len(closed["days"]) == 3 and closed["days"][0]["coverage"]["score"] == 1
    assert len(daily.run(source, ReadOnly(), archive, root)["days"]) == 2
    assert source.stats_calls == 3
    assert report["performance"][0]["pending"] == 1
