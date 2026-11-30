"""Read-side verification and statistics for the append-only V4 bundle ledger."""
import base64
from collections import defaultdict
from datetime import datetime, timezone
from hashlib import sha256
import json

from app.analysis.daily_prediction import MARKETS, settled_outcomes, summarize
from app.analysis.prediction_ledger_v4 import snapshot_digest, utc, validate_snapshot
from app.jobs.prediction_bundle_v4 import verified_kickoff
from app.jobs.prediction_ledger_evidence import TrustPolicy, publication_digest, validate_result, verify_envelope


def trust_registry(raw):
    entries = json.loads(raw)
    policies = {}
    fingerprints = {}
    for entry in entries:
        key = base64.b64decode(entry["public_key"], validate=True)
        kind, authority, key_id = entry["kind"], entry["authority"], entry["key_id"]
        if len(key) != 32 or kind not in {"KICKOFF", "DELIVERY", "RESULT"} or not authority or not key_id:
            raise ValueError("INVALID_TRUST_POLICY")
        identity = kind, authority, key_id
        if identity in policies or (key in fingerprints and fingerprints[key] != (kind, authority)):
            raise ValueError("LEDGER_TRUST_KEYS_MUST_BE_INDEPENDENT")
        fingerprints[key] = kind, authority
        sources = tuple(tuple(source) for source in entry.get("sources", ()))
        if kind == "RESULT" and (any(len(source) != 3 or not all(source) for source in sources)
                                 or len({source[1] for source in sources}) < 2
                                 or len({source[0] for source in sources}) != len(sources)):
            raise ValueError("INDEPENDENT_RESULT_SOURCES_REQUIRED")
        audience = entry.get("audience", "")
        if kind == "DELIVERY" and not audience:
            raise ValueError("DELIVERY_AUDIENCE_REQUIRED")
        policies[identity] = TrustPolicy(authority, key_id, key, kind, sources, audience)
    if {key[0] for key in policies} != {"KICKOFF", "DELIVERY", "RESULT"}:
        raise ValueError("INCOMPLETE_LEDGER_TRUST")
    authorities = {(kind, authority) for kind, authority, _ in policies}
    if len({authority for _, authority in authorities}) != len(authorities):
        raise ValueError("LEDGER_TRUST_AUTHORITIES_MUST_BE_INDEPENDENT")
    return policies


def policy_for(payload, policies):
    return policies.get(tuple(payload.get(key) for key in ("kind", "authority", "key_id")))


def verified_event(event, publication, policies):
    payload = event.payload
    policy = policy_for(payload, policies)
    if (verify_envelope(payload, event.signature, policy) != event.payload_sha256
            or sha256(policy.public_key).hexdigest() != event.public_key_sha256
            or utc(datetime.fromisoformat(payload["observed_at"])) != utc(event.observed_at)):
        raise ValueError("INVALID_STORED_EVIDENCE")
    match = {key: str(getattr(publication, key)) for key in
             ("match_id", "provider", "provider_match_id", "league_id", "season", "home_team", "away_team")}
    match["kickoff_at"] = utc(publication.kickoff_at).isoformat()
    if payload.get("match") != match or event.kind != policy.kind or utc(event.observed_at) > utc(event.received_at):
        raise ValueError("EVIDENCE_MATCH_MISMATCH")
    if event.kind == "DELIVERY":
        if (payload.get("publication_id") != str(publication.id)
                or payload.get("publication_sha256") != publication_digest(publication)
                or payload.get("access") != "PUBLICLY_RETRIEVED"
                or payload.get("audience") != policy.audience
                or not utc(publication.published_at) <= utc(event.observed_at) <= utc(event.received_at) < utc(publication.kickoff_at)):
            raise ValueError("PUBLICATION_DELIVERY_UNVERIFIED")
    else:
        if utc(event.observed_at) < utc(publication.kickoff_at):
            raise ValueError("RESULT_BEFORE_KICKOFF")
        validate_result(payload, policy)
    return payload


def public_record(publication, events, policies):
    """Only independently reverified deliveries are eligible for public display."""
    snapshot = publication.snapshot
    delivery = next((event for event in events if event.kind == "DELIVERY"), None)
    if delivery is None:
        return None
    try:
        if snapshot_digest(snapshot) != publication.feature_sha256:
            raise ValueError("SNAPSHOT_HASH_MISMATCH")
        kickoff_proof = snapshot["kickoff_evidence"]
        payload = kickoff_proof["payload"]
        fixture, kickoff = verified_kickoff(payload, kickoff_proof["signature"], policy_for(payload, policies),
                                            now=utc(datetime.now(timezone.utc)))
        if kickoff != utc(publication.kickoff_at) or any(
            fixture[key] != snapshot[key] for key in ("match_id", "league", "season", "home_team", "away_team")
        ):
            raise ValueError("KICKOFF_EVIDENCE_MISMATCH")
        canonical = {**snapshot, **{key: datetime.fromisoformat(snapshot[key])
                                   for key in ("kickoff_at", "created_at", "observation_cutoff")},
                     "input_observed_at": [datetime.fromisoformat(value) for value in snapshot["input_observed_at"]]}
        if (validate_snapshot(canonical, trusted_now=utc(publication.published_at))["status"] != "CANDIDATE_VALIDATED"
                or not utc(canonical["observation_cutoff"]) <= utc(canonical["created_at"])
                <= utc(publication.published_at) <= utc(delivery.observed_at) < kickoff):
            raise ValueError("INVALID_TEMPORAL_ORDER")
        verified_event(delivery, publication, policies)
    except (KeyError, TypeError, ValueError):
        return None
    result = None
    superseded = {event.supersedes_id for event in events if event.kind == "RESULT"}
    latest = [event for event in events if event.kind == "RESULT" and event.id not in superseded]
    current_result = latest[0] if len(latest) == 1 else None
    if current_result:
        try:
            result = verified_event(current_result, publication, policies)
        except (KeyError, TypeError, ValueError):
            pass
    status = result["status"] if result else "RESULT_UNVERIFIED" if latest else "PENDING"
    actual = [result["home_score"], result["away_score"]] if status == "FINAL" else None
    return {
        "id": publication.id, "match_id": snapshot["match_id"], "league": snapshot["league"],
        "season": snapshot["season"], "model_version": snapshot["model_version"],
        "home_team": snapshot["home_team"], "away_team": snapshot["away_team"],
        "observation_cutoff": snapshot["observation_cutoff"], "created_at": snapshot["created_at"],
        "kickoff_at": snapshot["kickoff_at"], "published_at": delivery.observed_at,
        "publication_status": "PUBLISHED", "publication_version": publication.publication_version,
        "supersedes_id": publication.supersedes_id, "snapshot_sha256": publication.feature_sha256,
        "status": status, "probabilities": snapshot["probabilities"], "actual_score": actual,
        "evaluation_status": "EVALUABLE" if actual is not None else "NOT_EVALUABLE",
        "delivery_evidence_id": delivery.id, "result_evidence_id": current_result.id if result else None,
    }


def metrics(records):
    groups = defaultdict(dict)
    for record in sorted(records, key=lambda value: (value["publication_version"], value["published_at"]), reverse=True):
        identity = record["league"], record["season"], record["match_id"]
        for group in (("overall", "all"), ("league", record["league"]), ("season", record["season"]),
                      ("model", record["model_version"])):
            groups[group].setdefault(identity, record)
    output = []
    for (dimension, scope), unique in sorted(groups.items()):
        eligible = [record for record in unique.values() if record["evaluation_status"] == "EVALUABLE"]
        markets = {}
        if eligible:
            for market in MARKETS:
                values = [({label: record["probabilities"][market][label] for label in MARKETS[market]},
                           settled_outcomes(record["actual_score"])[market])
                          for record in eligible]
                wins = sum(max(prob, key=prob.__getitem__) == actual for prob, actual in values)
                markets[market] = {**summarize(values), "won": wins, "lost": len(values) - wins}
        output.append({"dimension": dimension, "scope": scope, "verified_publications": len(unique),
                       "evaluated": len(eligible), "markets": markets or None})
    return {"status": "AVAILABLE" if any(group["evaluated"] for group in output) else "NOT_EVALUABLE",
            "groups": output}
