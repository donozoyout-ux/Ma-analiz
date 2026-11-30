"""Operator-only V4 ledger transactions. No HTTP writer or automatic transport."""
from datetime import date, datetime
from uuid import NAMESPACE_URL, uuid4, uuid5

from sqlalchemy import select, text

from app.analysis.daily_prediction import VERSION, fit, known_before, market_probabilities
from app.analysis.prediction_ledger_v4 import snapshot_digest, utc, validate_snapshot
from app.analysis.r2_match_analysis import ISTANBUL, LEAGUES
from app.api.r2_match_analysis import load
from app.jobs.european_league_r2 import SEASONS, source_block
from app.jobs.prediction_ledger_evidence import (accept_evidence, require_runtime_role, verify_envelope)
from app.models.prediction_ledger import PredictionPublication

BUNDLE = "V4_BUNDLE"


def verified_kickoff(payload, signature, policy, *, now):
    verify_envelope(payload, signature, policy)
    if (policy.kind != "KICKOFF" or payload.get("schema") != "ma-v4-kickoff/v1"
            or not isinstance(payload.get("event_id"), str) or not payload["event_id"].strip()
            or not isinstance(payload.get("artifact_ref"), str) or not payload["artifact_ref"].strip()):
        raise ValueError("INVALID_KICKOFF_EVIDENCE")
    fixture = payload["fixture"]
    kickoff = utc(datetime.fromisoformat(fixture["kickoff_at"]))
    observed = utc(datetime.fromisoformat(payload["observed_at"]))
    if not observed <= now or not observed < kickoff:
        raise ValueError("INVALID_KICKOFF_OBSERVATION")
    day = date.fromisoformat(fixture["date"])
    if kickoff.astimezone(ISTANBUL).date() != day:
        raise ValueError("KICKOFF_DATE_MISMATCH")
    league, season = fixture["league"], fixture["season"]
    if league not in LEAGUES or season not in SEASONS or source_block(league, season):
        raise ValueError("UNSUPPORTED_ARCHIVE_SCOPE")
    if not date(int(season[:4]), 7, 1) <= day < date(int(season[-4:]), 7, 1):
        raise ValueError("MATCH_OUTSIDE_SEASON")
    return fixture, kickoff


def iso_snapshot(snapshot):
    return {**snapshot, **{key: utc(snapshot[key]).isoformat()
                           for key in ("observation_cutoff", "created_at", "kickoff_at")},
            "input_observed_at": [utc(stamp).isoformat() for stamp in snapshot["input_observed_at"]]}


def record(session, *, kickoff_payload, signature, policy, observation_cutoff, idempotency_key,
           version=1, supersedes_id=None, enabled=False):
    """Authenticate through the caller's dedicated DB login and recompute from verified R2.

    Run in a transaction owned by the invoking service. Failure must roll it back.
    """
    if not enabled:
        raise ValueError("V4_RECORDING_DISABLED")
    require_runtime_role(session, "ma_ledger_writer")
    if not isinstance(idempotency_key, str) or not idempotency_key.strip() or len(idempotency_key) > 128:
        raise ValueError("INVALID_IDEMPOTENCY_KEY")
    if type(version) is not int or version < 1 or (version == 1) != (supersedes_id is None):
        raise ValueError("INVALID_PUBLICATION_VERSION")
    now = utc(session.scalar(text("SELECT clock_timestamp()")))
    fixture, kickoff = verified_kickoff(kickoff_payload, signature, policy, now=now)
    cutoff = utc(observation_cutoff)
    if cutoff > now:
        raise ValueError("INVALID_TEMPORAL_ORDER")
    request = {"kickoff_payload": kickoff_payload, "signature": signature, "cutoff": cutoff.isoformat(),
               "version": version, "supersedes_id": str(supersedes_id) if supersedes_id else None}
    request_sha = snapshot_digest(request)
    session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                    {"key": "publication:" + idempotency_key})
    existing = session.scalar(select(PredictionPublication).where(
        PredictionPublication.idempotency_key == idempotency_key))
    if existing:
        if existing.market != BUNDLE or existing.snapshot.get("request_sha256") != request_sha:
            raise ValueError("IDEMPOTENCY_CONFLICT")
        return existing
    if now >= kickoff:
        raise ValueError("KICKOFF_ALREADY_REACHED")
    league, season, native = fixture["league"], fixture["season"], fixture["match_id"]
    rows = load(league, season)
    target = next((row for row in rows if row["id"] == native), None)
    if (target is None or target["regulation"] is not None
            or any(target[key] != fixture[key] for key in ("date", "home_team", "away_team"))):
        raise ValueError("VERIFIED_FIXTURE_MISMATCH")
    if target["observed_at"] is None or target["observed_at"] > now:
        raise ValueError("INSUFFICIENT_TEMPORAL_EVIDENCE")
    history = known_before(rows, target, cutoff.astimezone(ISTANBUL), require_evidence=True)
    coverage, expected = fit(history, target)
    if expected is None:
        raise ValueError("INSUFFICIENT_DATA")
    snapshot = {
        "match_id": native, "league": league, "season": season, "model_version": VERSION,
        "home_team": target["home_team"], "away_team": target["away_team"],
        "kickoff_at": kickoff, "created_at": now, "observation_cutoff": cutoff,
        "training_ids": [row["id"] for row in history],
        "input_observed_at": sorted({row["observed_at"] for row in history}),
        "input_evidence": [{"match_id": row["id"], "observed_at": utc(row["observed_at"]).isoformat(),
                            "source_url": row.get("source_url")} for row in history],
        "fixture_observed_at": utc(target["observed_at"]).isoformat(), "fixture_source_url": target.get("source_url"),
        "kickoff_evidence": {"payload": kickoff_payload, "signature": signature}, "coverage": coverage,
        "probabilities": market_probabilities(*expected), "request_sha256": request_sha,
    }
    validate_snapshot(snapshot, trusted_now=now)
    snapshot = iso_snapshot(snapshot)
    identifier = uuid4()
    match_uuid = uuid5(NAMESPACE_URL, f"ma-r2/{league}/{season}/{native}")
    entry = PredictionPublication(id=identifier, prediction_id=identifier, match_id=match_uuid,
        idempotency_key=idempotency_key, provider="verified-r2", provider_match_id=native,
        league_id=league, season=season, home_team=target["home_team"], away_team=target["away_team"],
        kickoff_at=kickoff, market=BUNDLE, selection="BUNDLE", probability=0, model_version=VERSION,
        feature_version=VERSION, feature_sha256=snapshot_digest(snapshot), snapshot=snapshot,
        publication_version=version, supersedes_id=supersedes_id)
    session.add(entry)
    session.flush()
    session.refresh(entry)
    return entry


def verify_delivery(session, *, policy, enabled=False, **event):
    if not enabled or policy.kind != "DELIVERY":
        raise ValueError("V4_DELIVERY_VERIFICATION_DISABLED_OR_WRONG_POLICY")
    return accept_evidence(session, policy=policy, enabled=True, **event)


def verify_result(session, *, policy, enabled=False, **event):
    if not enabled or policy.kind != "RESULT":
        raise ValueError("V4_RESULT_VERIFICATION_DISABLED_OR_WRONG_POLICY")
    return accept_evidence(session, policy=policy, enabled=True, **event)
