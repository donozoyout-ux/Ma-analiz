"""V4 offline publication gate -- no storage or network access."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.analysis import prediction_ledger_v4 as gate
from app.analysis.daily_prediction import VERSION, MARKETS
from app.main import app


def example():
    now = datetime(2026, 11, 30, 19, 0, tzinfo=timezone.utc)
    snapshot = {
        "match_id": "source:match-123",
        "league": "de.bl1", "season": "2026-2027", "model_version": VERSION,
        "kickoff_at": now + timedelta(days=1),
        "created_at": now, "observation_cutoff": now - timedelta(hours=1),
        "input_observed_at": [now - timedelta(hours=3)],
        "training_ids": ["source:history-1", "source:history-2"],
        "probabilities": {
            "1X2": {"1": .45, "X": .30, "2": .25},
            "OVER_UNDER_2_5": {"OVER": .54, "UNDER": .46},
            "BTTS": {"YES": .6, "NO": .4},
        },
    }
    assert set(snapshot["probabilities"]) == set(MARKETS)
    return snapshot, now


def test_candidate_validity_does_not_claim_external_delivery():
    snapshot, now = example()
    result = gate.validate_snapshot(snapshot, trusted_now=now)
    assert result["status"] == "CANDIDATE_VALIDATED"
    assert result["publication_eligible"] is False
    assert len(gate.snapshot_digest(snapshot)) == 64
    assert gate.snapshot_digest(snapshot) == gate.snapshot_digest(deepcopy(snapshot))


def test_kickoff_unknown_is_fail_closed():
    snapshot, now = example()
    snapshot["kickoff_at"] = None
    assert gate.validate_snapshot(snapshot, trusted_now=now)["status"] == "KICKOFF_UNKNOWN"


@pytest.mark.parametrize("field", ["created_at", "observation_cutoff", "kickoff_at"])
def test_timezone_required(field):
    snapshot, now = example()
    snapshot[field] = snapshot[field].replace(tzinfo=None)
    with pytest.raises(ValueError, match="TIMEZONE_REQUIRED"):
        gate.validate_snapshot(snapshot, trusted_now=now)


def test_future_creation_is_rejected():
    snapshot, now = example()
    snapshot["created_at"] = now + timedelta(minutes=1)
    with pytest.raises(ValueError, match="INVALID_TEMPORAL_ORDER"):
        gate.validate_snapshot(snapshot, trusted_now=now)


def test_post_kickoff_creation_is_rejected():
    snapshot, now = example()
    snapshot["kickoff_at"] = now
    with pytest.raises(ValueError, match="INVALID_TEMPORAL_ORDER"):
        gate.validate_snapshot(snapshot, trusted_now=now)


def test_future_source_evidence_is_rejected():
    snapshot, now = example()
    snapshot["input_observed_at"] = [now]
    with pytest.raises(ValueError, match="INPUT_OBSERVED_AFTER_CUTOFF"):
        gate.validate_snapshot(snapshot, trusted_now=now)


def test_absent_source_evidence_cannot_publish():
    snapshot, now = example()
    snapshot["input_observed_at"] = []
    result = gate.validate_snapshot(snapshot, trusted_now=now)
    assert result["status"] == "INSUFFICIENT_TEMPORAL_EVIDENCE"
    assert result["publication_eligible"] is False


@pytest.mark.parametrize("invalid", [
    {"1X2": {"1": 0.3, "X": .3, "2": .3}},
    {"1X2": {"1": float("nan"), "X": .3, "2": .7}},
    {"1X2": {"1": True, "X": .3, "2": .7}},
])
def test_invalid_probability_distribution(invalid):
    snapshot, now = example()
    snapshot["probabilities"]["1X2"] = invalid["1X2"]
    with pytest.raises(ValueError, match="INVALID_PROBABILITIES"):
        gate.validate_snapshot(snapshot, trusted_now=now)


def test_duplicate_training_identity_rejected():
    snapshot, now = example()
    snapshot["training_ids"].append(snapshot["training_ids"][0])
    with pytest.raises(ValueError, match="INVALID_TRAINING_SCOPE"):
        gate.validate_snapshot(snapshot, trusted_now=now)


def test_target_not_training_and_model_version():
    snapshot, now = example()
    snapshot["training_ids"].append(snapshot["match_id"])
    with pytest.raises(ValueError, match="INVALID_TRAINING_SCOPE"):
        gate.validate_snapshot(snapshot, trusted_now=now)
    snapshot, now = example()
    snapshot["model_version"] = "unapproved"
    with pytest.raises(ValueError, match="MODEL_VERSION_MISMATCH"):
        gate.validate_snapshot(snapshot, trusted_now=now)


def test_readiness_does_not_invent_predictions_or_accuracy():
    client = TestClient(app)
    value = client.get("/api/v1/analysis/v4/ledger-readiness").json()
    assert value["can_publish"] is False
    assert value["can_settle"] is False
    assert value["status"] == "NOT_CONFIGURED"
    assert value["model_evaluation"] == "NOT_EVALUABLE"
    assert value["verified_publications"] == 0
    assert client.get("/api/v1/analysis/v4/ledger").json()["items"] == []
    assert client.get("/api/v1/analysis/v4/performance").json()["status"] == "NOT_EVALUABLE"
    assert client.post("/api/v1/analysis/v4/ledger").status_code == 405
