"""Synthetic attestations and archive fixtures, isolated loopback PostgreSQL only."""
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import time
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.analysis.prediction_ledger_projection import trust_registry
from app.analysis.r2_match_analysis import ISTANBUL
from app.api import prediction_ledger_v4 as api
from app.jobs import prediction_bundle_v4 as bundle
from app.jobs.prediction_ledger_evidence import canonical, publication_digest
from app.main import app
from app.models.prediction_ledger import PredictionEvidence, PredictionPublication
from test_prediction_ledger_postgres import db


def signed(payload, private):
    return base64.b64encode(private.sign(canonical(payload))).decode()


@pytest.fixture
def proof(monkeypatch):
    private = {kind: Ed25519PrivateKey.generate() for kind in ("KICKOFF", "DELIVERY", "RESULT")}
    sources = [("test-site-a", "test-org-a", "test-permission-a"), ("test-site-b", "test-org-b", "test-permission-b")]
    entries = [{"kind": kind, "authority": f"test-{kind}", "key_id": "test-key", "audience": "test-public",
                "sources": sources, "public_key": base64.b64encode(key.public_key().public_bytes_raw()).decode()}
               for kind, key in private.items()]
    policies = trust_registry(json.dumps(entries))
    return private, {kind: policies[kind, f"test-{kind}", "test-key"] for kind in private}, sources


def candidate(monkeypatch, proof, *, duration=30):
    now = datetime.now(timezone.utc)
    kickoff = now + timedelta(seconds=duration)
    kickoff_day = kickoff.astimezone(ISTANBUL).date()
    year = kickoff_day.year if kickoff_day.month >= 7 else kickoff_day.year - 1
    season = f"{year}-{year+1}"
    monkeypatch.setattr(bundle, "SEASONS", (season,))
    monkeypatch.setattr(bundle, "source_block", lambda *_: None)
    native = f"isolated-fixture-{uuid4()}"
    fixture = {"match_id": native, "league": "de.bl1", "season": season, "date": kickoff_day.isoformat(),
               "home_team": "Synthetic Alpha", "away_team": "Synthetic Beta", "kickoff_at": kickoff.isoformat()}
    target = {**fixture, "id": native, "regulation": None, "observed_at": now - timedelta(days=1)}
    rows = [target]
    for age in range(3, 40):
        observed = now - timedelta(days=age)
        rows.append({**target, "id": f"training-{age}", "date": observed.astimezone(ISTANBUL).date().isoformat(),
                     "regulation": [2, 1], "observed_at": observed})
    rows.append({**rows[-1], "id": "observed-too-late", "observed_at": now})
    monkeypatch.setattr(bundle, "load", lambda *_: rows)
    payload = {"kind": "KICKOFF", "authority": "test-KICKOFF", "key_id": "test-key",
               "schema": "ma-v4-kickoff/v1", "event_id": str(uuid4()), "artifact_ref": "isolated-kickoff-proof",
               "observed_at": (now - timedelta(seconds=1)).isoformat(), "fixture": fixture}
    return {"kickoff_payload": payload, "signature": signed(payload, proof[0]["KICKOFF"]),
            "policy": proof[1]["KICKOFF"], "observation_cutoff": now - timedelta(seconds=1),
            "idempotency_key": f"isolated-{uuid4()}", "enabled": True}, kickoff


def invoke(engine, role, operation, **params):
    with Session(engine, expire_on_commit=False) as session, session.begin():
        session.execute(text(f"SET LOCAL ROLE {role}"))
        return operation(session, **params)


def event(publication, proof, kind, *, status="FINAL", scores=(2, 1), supersedes=None):
    now = datetime.now(timezone.utc)
    match = {key: str(getattr(publication, key)) for key in
             ("match_id", "provider", "provider_match_id", "league_id", "season", "home_team", "away_team")}
    match["kickoff_at"] = publication.kickoff_at.astimezone(timezone.utc).isoformat()
    payload = {"kind": kind, "authority": f"test-{kind}", "key_id": "test-key",
               "schema": "ma-ledger-evidence/v1", "match": match, "event_id": str(uuid4()),
               "observed_at": now.isoformat()}
    if kind == "DELIVERY":
        payload.update(publication_id=str(publication.id), publication_sha256=publication_digest(publication),
                       audience="test-public", access="PUBLICLY_RETRIEVED")
    else:
        period = "REGULATION_90_PLUS_STOPPAGE"
        payload.update(status=status, period=period, home_score=scores[0], away_score=scores[1],
                       supersedes_id=str(supersedes) if supersedes else None,
                       sources=[{"name": name, "permission_ref": permission, "period": period,
                                 "status": status, "home_score": scores[0], "away_score": scores[1],
                                 "source_match_id": f"fixture-{org}", "artifact_ref": f"isolated-{org}",
                                 "sha256": "a"*64} for name, org, permission in proof[2]])
    return {"publication_id": publication.id, "payload": payload, "signature": signed(payload, proof[0][kind]),
            "policy": proof[1][kind], "enabled": True}


def test_signed_delivery_result_revision_and_public_performance(db, monkeypatch, proof):
    params, kickoff = candidate(monkeypatch, proof, duration=5)
    engine = db.get_bind()
    publish = invoke(engine, "ma_ledger_writer", bundle.record, **params)
    assert "observed-too-late" not in publish.snapshot["training_ids"]
    assert publish.provider_match_id not in publish.snapshot["training_ids"]
    verified = event(publish, proof, "DELIVERY")
    with pytest.raises(ValueError, match="UNSAFE_LEDGER_RUNTIME_ROLE"):
        invoke(engine, "ma_ledger_result_verifier", bundle.verify_delivery, **verified)
    with pytest.raises(ValueError, match="INVALID_EVIDENCE_SIGNATURE"):
        invoke(engine, "ma_ledger_verifier", bundle.verify_delivery, **{**verified, "signature": "bad"})
    policies = {(p.kind, p.authority, p.key_id): p for p in proof[1].values()}

    def read_only():
        with Session(engine) as session, session.begin():
            session.execute(text("SET TRANSACTION READ ONLY"))
            session.execute(text("SET LOCAL ROLE ma_ledger_reader"))
            yield session, policies

    app.dependency_overrides[api.read_ledger] = read_only
    try:
        client = TestClient(app)
        base = "/api/v1/analysis/v4"
        assert client.get(f"{base}/ledger/{publish.id}").status_code == 404
        delivered = invoke(engine, "ma_ledger_verifier", bundle.verify_delivery, **verified)
        assert client.get(f"{base}/ledger/{publish.id}").json()["status"] == "PENDING"
        time.sleep(max(0, (kickoff - datetime.now(timezone.utc)).total_seconds()) + .1)
        result = event(publish, proof, "RESULT")
        with pytest.raises(ValueError, match="UNSAFE_LEDGER_RUNTIME_ROLE"):
            invoke(engine, "ma_ledger_verifier", bundle.verify_result, **result)
        conflict = {**result["payload"], "sources": [*result["payload"]["sources"]]}
        conflict["sources"][1] = {**conflict["sources"][1], "away_score": 9}
        with pytest.raises(ValueError, match="INDEPENDENT_RESULT_DISAGREEMENT"):
            invoke(engine, "ma_ledger_result_verifier", bundle.verify_result,
                   **{**result, "payload": conflict, "signature": signed(conflict, proof[0]["RESULT"])})
        settled = invoke(engine, "ma_ledger_result_verifier", bundle.verify_result, **result)
        data = client.get(f"{base}/performance", params={"model":publish.model_version,
                          "season": publish.season}).json()
        overall = next(group for group in data["groups"] if group["dimension"] == "overall")
        assert data["status"] == "AVAILABLE" and overall["evaluated"] >= 1
        assert overall["markets"]["1X2"]["brier"] > 0 and overall["markets"]["BTTS"]["log_loss"] > 0
        assert all(group["scope"] for group in data["groups"])
        revised = event(publish, proof, "RESULT", scores=(0, 0), supersedes=settled.id)
        correction = invoke(engine, "ma_ledger_result_verifier", bundle.verify_result, **revised)
        detail = client.get(f"{base}/ledger/{publish.id}").json()
        assert detail["actual_score"] == [0, 0]
        assert {item["id"] for item in detail["events"]} == {str(delivered.id), str(settled.id), str(correction.id)}
        cancelled = event(publish, proof, "RESULT", status="CANCELLED", scores=(None, None), supersedes=correction.id)
        invoke(engine, "ma_ledger_result_verifier", bundle.verify_result, **cancelled)
        assert client.get(f"{base}/ledger/{publish.id}").json()["evaluation_status"] == "NOT_EVALUABLE"
        with pytest.raises(ValueError, match="KICKOFF_ALREADY_REACHED"):
            invoke(engine, "ma_ledger_writer", bundle.record, **{**params, "idempotency_key":"too-late-"+str(uuid4())})
    finally:
        app.dependency_overrides.pop(api.read_ledger)


def test_replay_concurrency_and_immutable_bundle(db, monkeypatch, proof):
    params, _ = candidate(monkeypatch, proof)
    engine = db.get_bind()
    with ThreadPoolExecutor(max_workers=2) as pool:
        one, two = list(pool.map(lambda _: invoke(engine, "ma_ledger_writer", bundle.record, **params), range(2)))
    assert one.id == two.id
    with pytest.raises(ValueError, match="IDEMPOTENCY_CONFLICT"):
        invoke(engine, "ma_ledger_writer", bundle.record,
               **{**params, "observation_cutoff": params["observation_cutoff"] - timedelta(seconds=1)})
    with pytest.raises(DBAPIError):
        invoke(engine, "ma_ledger_writer", bundle.record, **{**params, "idempotency_key":str(uuid4())})
    version2 = invoke(engine, "ma_ledger_writer", bundle.record, **{**params, "version":2, "supersedes_id":one.id,
                                                                   "idempotency_key":str(uuid4())})
    assert version2.supersedes_id == one.id
    for statement in ("UPDATE prediction_publications SET snapshot = '{}'::jsonb WHERE id=:id",
                      "DELETE FROM prediction_publications WHERE id=:id"):
        with pytest.raises(DBAPIError), db.begin_nested():
            db.execute(text(statement), {"id":one.id})
    assert db.scalar(select(PredictionPublication).where(PredictionPublication.id == one.id)).snapshot["match_id"]
    assert not db.scalar(select(PredictionEvidence).where(PredictionEvidence.publication_id == one.id))
