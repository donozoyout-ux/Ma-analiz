from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.analysis import daily_prediction as model, daily_preview
from app.analysis.r2_match_analysis import ISTANBUL, cutoff_at
from app.api import daily_prediction as api
from app.api.daily_fixtures import collect_fixtures
from app.jobs.daily_analysis_worker import ArchiveReads
from app.jobs.european_league_r2 import BUCKET, source_for
from app.main import app
from app.providers.openligadb import LICENCE, LICENCE_URL
from app.storage.r2 import InMemoryObjectStore
from test_daily_analysis_worker import put_day

DAY = date(2026, 12, 5)
NOW = datetime(2026, 12, 5, 0, 20, tzinfo=ISTANBUL)
SEASON = "2026-2027"
LEAGUE = "de.bl1"


def live(*matches):
    return {"available_leagues": [LEAGUE], "licence": LICENCE, "licence_url": LICENCE_URL,
            "matches": matches}


def scheduled(start, *, away="TSG Hoffenheim", native="12"):
    return {"league_id": LEAGUE, "provider_match_id": native, "home_team": "A", "away_team": away,
            "start_time": start, "source_observed_at": NOW.isoformat(), "status": "SCHEDULED", "score": None}


def test_real_source_day_drift_midnight_alias_and_archive_identity():
    store = InMemoryObjectStore()
    archive_day = DAY + timedelta(days=1)
    rows, _ = put_day(store, source_for(LEAGUE, SEASON), archive_day, [("A", "TSG 1899 Hoffenheim", None)])

    def catalog(pin):
        return {"raw_sha256": "a" * 64}, rows if pin.league == LEAGUE else []

    source = live(scheduled("2026-12-04T22:30:00Z"))
    found = collect_fixtures(ArchiveReads(store, 180), DAY, NOW, catalog_loader=catalog, live_loader=lambda _: source)
    assert found["partition_matches"] == 0
    assert found["linked_archive_matches"] == found["timed_matches"] == 1
    target, = found["matches"]
    assert target["id"] == rows[0]["id"]
    assert target["date"] == "2026-12-05" and target["archive_day"] == "2026-12-06"
    assert target["kickoff_time"] == "2026-12-04T22:30:00+00:00"
    assert target["kickoff_istanbul"] == "2026-12-05T01:30:00+03:00"
    assert target["source"] == "OpenLigaDB" and target["licence"] == LICENCE
    assert found["blocked_leagues"] == [{"league_id": "tr.1", "reason": "BLOCKED_SOURCE_LICENSE"}]

    wrong_day = collect_fixtures(ArchiveReads(store, 180), archive_day, NOW,
                                 catalog_loader=catalog, live_loader=lambda _: source)
    assert wrong_day["partition_matches"] == 1 and wrong_day["matches"] == []


def test_pinned_source_without_r2_stays_date_only():
    source = source_for("en.pl", SEASON)
    store = InMemoryObjectStore()
    rows, _ = put_day(store, source, DAY, [("Home", "Away", None)])
    report = collect_fixtures(InMemoryObjectStore(), DAY, NOW, live_loader=lambda _: live(),
                              catalog_loader=lambda pin: ({"raw_sha256": "b" * 64},
                                                          rows if pin.league == "en.pl" else []))
    target, = report["matches"]
    assert report["timed_matches"] == report["linked_archive_matches"] == 0
    assert target["source"] == "OpenFootball" and target["archive_day"] is None
    assert target["kickoff_time"] is None and target["date"] == DAY.isoformat()


def sample_fixture(kickoff):
    return {"id":"stable","league_id":LEAGUE,"league_name":"Bundesliga","season":SEASON,"date":DAY.isoformat(),
            "home_team":"A","away_team":"B","source":"OpenLigaDB" if kickoff else "OpenFootball",
            "source_match_id":"35","source_observed_at":NOW.isoformat(),"licence":LICENCE,
            "kickoff_time":kickoff,"archive_day":None,"status":"SCHEDULED","score":None,
            "source_url":"https://example.com/fixture"}


def make_history():
    rows = []
    for offset in range(2, 23):
        when = DAY - timedelta(days=offset)
        for side in ("A", "B"):
            home, away = (side, side + " Opp") if offset % 2 == 0 else (side + " Opp", side)
            rows.append({"id":f"{side}{offset}","home_team":home,"away_team":away,"date":when.isoformat(),
                         "observed_at":cutoff_at(when)+timedelta(hours=23),"regulation":(2,1)})
    # Even if a future result turns up in the archive, it cannot enter the preview.
    rows.append({"id":"later","home_team":"A","away_team":"B","date":"2026-12-06",
                 "observed_at":cutoff_at(DAY)-timedelta(minutes=1),"regulation":(90,0)})
    return rows


def test_time_evidence_gates_calibrated_preview_and_preserves_5_10_20():
    history = make_history()
    known_calibration = {"markets":{"BTTS":{"passed":True}}}
    forecast = daily_preview.statistical_preview(sample_fixture("2026-12-05T15:30:00+00:00"),
                                                history, known_calibration, NOW)
    assert forecast["publication_status"] == "UNPUBLISHED"
    assert set(forecast["forecast"]["probabilities"]) == {"BTTS"}
    assert [forecast["statistics"][0]["windows"][str(n)]["matches"] for n in (5, 10, 20)] == [5, 10, 20]
    assert forecast["forecast"]["coverage"]["league"] == 42
    late = daily_preview.statistical_preview(sample_fixture("2026-12-04T21:00:00Z"),
                                             history, known_calibration, NOW)
    date_only = daily_preview.statistical_preview(sample_fixture(None), history, known_calibration, NOW)
    for item in (late, date_only):
        assert item["forecast"]["status"] == "KICKOFF_UNVERIFIED"
        assert not item["forecast"]["probabilities"]
    assert not daily_preview.candidate(sample_fixture("2026-12-04T21:00:00Z"), NOW)


def test_prediction_feed_uses_combined_fixture_and_preserves_no_publish(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW

    store = InMemoryObjectStore()
    store.bucket, store.client = BUCKET, SimpleNamespace(close=lambda: None)
    fixture = sample_fixture("2026-12-05T15:30:00Z")
    report = {"day": DAY.isoformat(), "season": SEASON, "matches": [fixture], "failures": []}
    monkeypatch.setattr(api, "datetime", Clock)
    monkeypatch.setattr(api, "R2ObjectStore", lambda **_: store)
    monkeypatch.setattr(api, "nearby_fixtures", lambda *args, **kwargs: report)
    monkeypatch.setattr(daily_preview, "history_for_fixture_day", lambda *args, **kwargs: (make_history(), 0))
    api._DAILY_FEED.clear()
    daily_preview._HISTORY.clear()
    try:
        client = TestClient(app)
        first = client.get("/api/v1/predictions/daily").json()
        assert first["published"] == []
        card, = first["statistical"]
        assert card["match_id"] == fixture["id"] and card["delivery"] == "PREVIEW"
        assert card["markets"] == {} and card["status"] == "MODEL_NOT_CALIBRATED"
        assert card["fixture_source"] == "OpenLigaDB" and card["history_source"] == "R2 / OpenFootball"
        assert first["metrics"]["windows_sufficient"] == {"5":1,"10":1,"20":1}
        assert client.get("/api/v1/predictions/daily").json()["metrics"]["cached_records"] == 1
        detail = client.get("/api/v1/analysis/v3/daily-match", params={
            "league": LEAGUE, "season": SEASON, "day": DAY.isoformat(),
            "match_id": "fixture:stable", "home_team": "A", "away_team": "B",
        }).json()
        assert detail["match"]["kickoff_status"] == "SOURCE_VERIFIED"
        assert detail["teams"][0]["windows"]["20"]["matches"] == 20
    finally:
        api._DAILY_FEED.clear()
        daily_preview._HISTORY.clear()



def test_daily_history_cache_uses_season_and_passes_read_deadline(monkeypatch):
    calls = []
    def load(store, league, season, day, *, deadline):
        assert deadline > daily_preview.monotonic()
        calls.append((league, season, day))
        return [{"season": season}], 1
    monkeypatch.setattr(daily_preview, "history_for_fixture_day", load)
    day = NOW.date()
    daily_preview._HISTORY.clear()
    try:
        assert daily_preview.cached_history_for_day(object(), "es.1", "2026-2027", day) == [{"season": "2026-2027"}]
        assert daily_preview.cached_history_for_day(object(), "es.1", "2026-2027", day) == [{"season": "2026-2027"}]
        assert daily_preview.cached_history_for_day(object(), "es.1", "2025-2026", day) == [{"season": "2025-2026"}]
        assert len(calls) == 2
    finally:
        daily_preview._HISTORY.clear()
