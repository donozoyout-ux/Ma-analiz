"""V4 immutable publication receipt validation -- offline, fail-closed.

An in-process timestamp, request body or archived score never demonstrates that
a prediction was publicly available before kickoff. This module does not publish,
persist, sign, or verify an external authority's signature.
"""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from math import isfinite
from typing import Any

from app.analysis.daily_prediction import MARKETS, VERSION


def utc(value: Any) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("TIMEZONE_REQUIRED")
    return value.astimezone(timezone.utc)


def validate_snapshot(snapshot: dict, *, trusted_now: datetime) -> dict:
    """Check a candidate snapshot for consistency, never for publication authenticity."""
    if not isinstance(snapshot, dict):
        raise ValueError("INVALID_SNAPSHOT")
    for key in ("match_id", "league", "season", "model_version"):
        if not isinstance(snapshot.get(key), str) or not snapshot[key].strip():
            raise ValueError("MISSING_IDENTITY")
    if snapshot["model_version"] != VERSION:
        raise ValueError("MODEL_VERSION_MISMATCH")
    kickoff = snapshot.get("kickoff_at")
    if kickoff is None:
        return {"status": "KICKOFF_UNKNOWN", "publication_eligible": False}
    cutoff, created, kickoff = [utc(snapshot.get(k)) for k in
                                    ("observation_cutoff", "created_at", "kickoff_at")]
    now = utc(trusted_now)
    if not cutoff <= created <= now or not created < kickoff:
        raise ValueError("INVALID_TEMPORAL_ORDER")
    observations = snapshot.get("input_observed_at")
    if not isinstance(observations, list) or not observations:
        return {"status": "INSUFFICIENT_TEMPORAL_EVIDENCE", "publication_eligible": False}
    if any(utc(value) > cutoff for value in observations):
        raise ValueError("INPUT_OBSERVED_AFTER_CUTOFF")
    training_ids = snapshot.get("training_ids")
    if (not isinstance(training_ids, list) or not training_ids
            or any(not isinstance(value, str) or not value.strip() for value in training_ids)
            or len(set(training_ids)) != len(training_ids)
            or snapshot["match_id"] in training_ids):
        raise ValueError("INVALID_TRAINING_SCOPE")
    markets = snapshot.get("probabilities")
    if not isinstance(markets, dict) or set(markets) != set(MARKETS):
        raise ValueError("INVALID_MARKETS")
    for market, choices in MARKETS.items():
        probabilities = markets[market]
        if (not isinstance(probabilities, dict) or set(probabilities) != set(choices)
                or any(type(p) not in (int, float) or not isfinite(p) or not 0 <= p <= 1
                       for p in probabilities.values())
                or abs(sum(probabilities.values()) - 1) > 1e-9):
            raise ValueError("INVALID_PROBABILITIES")
    return {"status": "CANDIDATE_VALIDATED", "publication_eligible": False,
            "reason": "EXTERNAL_DELIVERY_AND_AUTHORITY_PROOF_NOT_CONFIGURED"}


def snapshot_digest(snapshot: dict) -> str:
    """Stable content digest -- NOT a signature or proof of external delivery."""
    def encode(value):
        if isinstance(value, datetime):
            return utc(value).isoformat()
        raise TypeError("UNSUPPORTED_SNAPSHOT_TYPE")
    raw = json.dumps(snapshot, default=encode, sort_keys=True,
                     separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()
    if len(raw) > 131072:
        raise ValueError("SNAPSHOT_TOO_LARGE")
    return sha256(raw).hexdigest()


def ledger_readiness() -> dict:
    """Expose the real production integration status, not a fictional ledger."""
    return {
        "version": "v4-evidence-gate.1",
        "status": "NOT_CONFIGURED",
        "can_publish": False,
        "can_settle": False,
        "verified_publications": 0,
        "model_evaluation": "NOT_EVALUABLE",
        "requirements": [
            "REVIEWED_LEDGER_SCHEMA_AND_MIGRATION",
            "SEPARATE_LEAST_PRIVILEGE_WRITER_AND_VERIFIER",
            "TRUSTED_KICKOFF_SOURCE",
            "INDEPENDENT_SIGNED_DELIVERY_RECEIPT",
            "INDEPENDENT_VERIFIED_RESULT_EVIDENCE",
            "OPERATOR_ENABLED_PUBLICATION_TRANSPORT",
        ],
        "note": "Content hashes and local timestamps are not independent publication proof.",
    }
