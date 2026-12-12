"""V6.5 isolated contract tests. All fixtures and source claims are synthetic."""
from datetime import datetime, timedelta, timezone

import pytest

from app.storage import r2_prediction_ledger as ledger
from app.storage.r2 import InMemoryObjectStore

NOW = datetime(2026, 12, 12, 9, tzinfo=timezone.utc)
KICK = NOW + timedelta(hours=6)
END = KICK + timedelta(hours=3)


def fixture():
    return {"id": "offline-1", "league_id": "de.bl1", "home_team": "Offline H",
            "away_team": "Offline A", "date": "2026-12-12", "status": "SCHEDULED",
            "score": None, "kickoff_time": KICK.isoformat(), "source_observed_at": NOW.isoformat()}


def forecast():
    return {"model": "offline-model-v1", "archive_sha256": "a"*64,
            "bulletin_sha256": "b"*64, "model_sha256": "c"*64, "evidence_observed_at": NOW.isoformat(),
            "output": {"1X2": [.7, .2, .1], "BTTS": [.2, .8], "CORNERS_OVER_9.5": [.3, .7]}}


def outcome():
    return {"match_id": "offline-1", "league": "de.bl1", "home_team": "Offline H",
            "away_team": "Offline A", "day": "2026-12-12", "observed_at": END.isoformat(),
            "status": "FINAL", "regulation_verified": True, "score": [2, 1],
            "source_receipts": [{"source": n, "sha256": h*64, "score": [2, 1],
                                 "observed_at": END.isoformat()}
                                for n, h in (("offline-A", "d"), ("offline-B", "e"))]}


def test_capture_settle_performance_and_pending_technical():
    s = InMemoryObjectStore()
    status, first = ledger.capture(s, fixture(), forecast(), now=NOW)
    assert status == "CREATED" and first["publishable"] is False
    assert ledger.capture(s, fixture(), forecast(), now=NOW)[0] == "UNCHANGED"
    assert ledger.performance(s, now=NOW)["pending"] == 1
    assert ledger.settle(s, "offline-1", outcome(), now=END)[0] == "CREATED"
    assert ledger.settle(s, "offline-1", outcome(), now=END)[0] == "UNCHANGED"
    result = ledger.performance(s, now=END, days=7)
    assert result["predictions"] == result["settled"] == result["partially_measured"] == 1
    assert result["pending"] == 0 and result["evaluated_markets"] == 2
    scores = result["models"][0]["markets"]
    assert scores["1X2"]["accuracy"] == 1 and scores["BTTS"]["accuracy"] == 1
    assert scores["1X2"]["brier"] == pytest.approx(.14)
    assert "CORNERS_OVER_9.5" not in scores
    assert result["publishable"] is False
    assert ledger.performance(s, now=END+timedelta(days=8), days=7)["predictions"] == 0
    assert ledger.performance(s, now=END+timedelta(days=8), days=30)["predictions"] == 1


@pytest.mark.parametrize("problem", ["late", "future", "bad_probs", "already_scored"])
def test_capture_rejections(problem):
    s = InMemoryObjectStore()
    f, p, now = fixture(), forecast(), NOW
    if problem == "late":
        now = KICK
    elif problem == "future":
        p["evidence_observed_at"] = (NOW+timedelta(seconds=1)).isoformat()
    elif problem == "bad_probs":
        p["output"]["1X2"] = [.7, .7, .7]
    else:
        f["score"] = [0, 0]
    with pytest.raises(ValueError):
        ledger.capture(s, f, p, now=now)
    assert not s.list_objects()


def test_immutable_conflict_and_tamper():
    s = InMemoryObjectStore()
    ledger.capture(s, fixture(), forecast(), now=NOW)
    p = forecast()
    p["output"]["BTTS"] = [.8, .2]
    with pytest.raises(ValueError, match="LEDGER_IMMUTABLE_CONFLICT"):
        ledger.capture(s, fixture(), p, now=NOW)
    s.put_object(ledger.key("prediction", "offline-1"), b"tampered", content_type="application/json")
    with pytest.raises(ValueError):
        ledger.performance(s, now=NOW)


@pytest.mark.parametrize("problem", ["same_source", "score_conflict", "wrong_team", "early"])
def test_settlement_rejections(problem):
    s = InMemoryObjectStore()
    ledger.capture(s, fixture(), forecast(), now=NOW)
    o = outcome()
    if problem == "same_source":
        o["source_receipts"][1]["source"] = o["source_receipts"][0]["source"]
    elif problem == "score_conflict":
        o["source_receipts"][0]["score"] = [1, 1]
    elif problem == "wrong_team":
        o["away_team"] = "Other"
    else:
        o["observed_at"] = NOW.isoformat()
    with pytest.raises(ValueError):
        ledger.settle(s, "offline-1", o, now=END)
    assert len(s.list_objects()) == 1


def test_live_writer_blocked():
    with pytest.raises(PermissionError, match="ISOLATED_LEDGER_ONLY"):
        ledger.capture(object(), fixture(), forecast(), now=NOW)


def test_agreeing_technical_claims_are_measured():
    s = InMemoryObjectStore()
    ledger.capture(s, fixture(), forecast(), now=NOW)
    o = outcome()
    o["corners"] = [6, 4]
    for r in o["source_receipts"]:
        r["corners"] = [6, 4]
    ledger.settle(s, "offline-1", o, now=END)
    result = ledger.performance(s, now=END)
    assert result["evaluated_markets"] == 3 and result["partially_measured"] == 0
    assert result["models"][0]["markets"]["CORNERS_OVER_9.5"]["accuracy"] == 1
