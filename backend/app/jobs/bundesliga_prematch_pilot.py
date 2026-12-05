"""Plan one real Bundesliga snapshot and gate a separately approved immutable write."""
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import time

from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
import httpx

from app.analysis import prematch_evidence as evidence
from app.analysis.r2_match_analysis import ISTANBUL
from app.api.daily_fixtures import fixture_pair
from app.api.r2_daily_bulletin import _season
from app.core.config import Settings
from app.jobs.european_league_r2 import BUCKET
from app.jobs.prematch_dry_run import run as run_dry
from app.providers.openligadb import OpenLigaDBProvider, ProviderError
from app.storage.r2 import InMemoryObjectStore, R2ObjectStore

LEAGUE = "de.bl1"
MAX_READS = 300
RESERVED_READS = 4
MAX_SESSION_SECONDS = 900
ACTIONS = ("GetObject", "HeadObject", "PutObject")
_VERIFIED_SCOPE = object()
READBACK_ERRORS = (BotoCoreError, ClientError, OSError, ValueError, TypeError, KeyError)


def _clock():
    return datetime.now(ISTANBUL)


def _prefix(day):
    return evidence.scope_prefix(evidence.EVIDENCE, LEAGUE, _season(day), day.isoformat())


def _object(planned):
    day = date.fromisoformat(planned["day"])
    objects = planned.get("objects", [])
    if (planned.get("mode") != "PLAN_ONLY" or planned.get("league") != LEAGUE
            or planned.get("max_matches") != 1 or planned.get("bucket") != BUCKET or len(objects) != 1
            or not 0 <= planned.get("r2_reads", MAX_READS) <= MAX_READS - RESERVED_READS):
        raise PermissionError("PILOT_PLAN_INVALID")
    item = objects[0]
    if (not isinstance(item.get("match_id"), str) or not item["match_id"]
            or not evidence.is_sha(item["input_sha256"]) or not evidence.is_sha(item["sha256"])
            or (item["day"], item["league"], item["season"], item["model_version"]) != (
                day.isoformat(), LEAGUE, _season(day), evidence.model.VERSION)
            or evidence.stamp(item["kickoff"]).astimezone(ISTANBUL).date() != day):
        raise PermissionError("PILOT_OBJECT_GRANT_INVALID")
    expected = (_prefix(day) + f"match={evidence.digest(item['match_id'].encode())}/model={evidence.model.VERSION}"
                f"/source={item['input_sha256']}.json")
    if item["key"] != expected:
        raise PermissionError("PILOT_OBJECT_GRANT_INVALID")
    return day, item


def _require_approval(item, approved_key, approved_sha256):
    if (approved_key, approved_sha256) != (item["key"], item["sha256"]):
        raise PermissionError("PILOT_NOT_AUTHORIZED")


def plan(day, read_store, *, clock=None, max_matches=1, fixture_loader=None, provider_match_id=None):
    """Use read-only source archive operations and an in-memory destination."""
    clock = clock or _clock
    if type(day) is not date or type(max_matches) is not int or max_matches != 1 or day != clock().astimezone(ISTANBUL).date():
        raise ValueError("PILOT_SCOPE_INVALID")
    scratch = InMemoryObjectStore()
    options = {"league": LEAGUE, "output": scratch, "max_matches": 1,
               "max_reads": MAX_READS - RESERVED_READS, "max_groq_calls": 0, "clock": clock}
    if fixture_loader is not None:
        options["fixture_loader"] = fixture_loader
    if provider_match_id is not None:
        options["provider_match_id"] = provider_match_id
    result = run_dry(day, read_store, **options)
    proposals = []
    for info in scratch.list_objects_bounded(_prefix(day), 1):
        captured, receipt = evidence.read_snapshot(scratch, info.key, clock())
        fixture = captured["inputs"]["fixture"]
        if not captured["inputs"]["training"]:
            continue
        proof = next(iter(captured["inputs"]["history_receipts"].values()))
        outside_key = proof["objects"][0][0] if "objects" in proof else proof["manifest_key"]
        proposals.append({
            "match_id": fixture["id"], "provider_match_id": fixture["source_match_id"],
            "home_team": fixture["home_team"], "away_team": fixture["away_team"],
            "day": day.isoformat(), "league": LEAGUE, "season": fixture["season"],
            "kickoff": fixture["kickoff_time"], "source_observed_at": captured["source_observed_at"],
            "source": fixture["source_url"], "source_revision": fixture["source_revision"],
            "source_sha256": fixture["source_sha256"],
            "licence": fixture["licence"], "licence_url": fixture["licence_url"],
            "model_version": captured["inputs"]["model"], "input_sha256": captured["input_sha256"],
            "calibration_status": captured["forecast"]["status"], "history": captured["forecast"]["coverage"],
            "key": receipt["key"], "sha256": receipt["sha256"], "scope_probe_key": outside_key,
        })
    operations = result["metrics"]["r2_operations"]
    return {"mode": "PLAN_ONLY", "day": day.isoformat(), "league": LEAGUE, "bucket": BUCKET,
            "max_matches": 1, "objects": proposals, "blocked_leagues": result["blocked_leagues"],
            "skipped": result["skipped"], "source_failures": result["sources"],
            "r2_read_operations": operations, "r2_reads": sum(operations.values()), "r2_read_limit": MAX_READS,
            "groq_calls": 0, "sql_writes": 0, "persisted": 0}, scratch


class ExactObjectWriter:
    """Only the operations needed by an independently authorized pilot are exposed."""

    def __init__(self, store, key, sha256, expires_at, *, verified_scope, remaining_reads):
        if verified_scope is not _VERIFIED_SCOPE:
            raise PermissionError("PILOT_TEMP_CREDENTIALS_UNVERIFIED")
        self._store = store
        self.key, self.sha256, self.expires_at = key, sha256, expires_at
        self.remaining_reads = remaining_reads

    @property
    def bucket(self):
        return self._store.bucket

    def _check(self, key, now):
        if key != self.key:
            raise PermissionError("PILOT_OBJECT_SCOPE_MISMATCH")
        if evidence.stamp(now) >= self.expires_at:
            raise PermissionError("PILOT_TEMP_CREDENTIALS_EXPIRED")

    def _put_approved_bytes(self, key, body, *, approved_sha256, clock):
        self._check(key, clock())
        if approved_sha256 != self.sha256:
            raise PermissionError("PILOT_NOT_AUTHORIZED")
        if self.remaining_reads < 1:
            raise PermissionError("PILOT_READ_BUDGET_EXHAUSTED")
        if evidence.digest(body) != self.sha256:
            raise PermissionError("PILOT_APPROVED_BYTES_MISMATCH")
        self._store.put_object_if_absent(key, body, content_type="application/json", metadata={"sha256": self.sha256})

    def get_object_with_info(self, key, limit):
        # The separately supplied pilot clock is checked before every receipt read.
        if key != self.key:
            raise PermissionError("PILOT_OBJECT_SCOPE_MISMATCH")
        if self.remaining_reads < 1:
            raise PermissionError("PILOT_READ_BUDGET_EXHAUSTED")
        self.remaining_reads -= 1
        return self._store.get_object_with_info(key, limit)

    def close(self):
        self._store.client.close()


def _denied(probe):
    try:
        probe()
    except ClientError as exc:
        return (exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") == 403
                and exc.response.get("Error", {}).get("Code") in ("AccessDenied", "Forbidden", "403"))
    return False


def writer_with_temporary_credentials(planned, read_store, *, endpoint, parent_access_key_id, api_token,
                                      approved_key=None, approved_sha256=None,
                                      clock=None, ttl_seconds=900, transport=None):
    """Request the exact object and action allowlist. No S3 write is used to verify it."""
    clock = clock or _clock
    day, item = _object(planned)
    _require_approval(item, approved_key, approved_sha256)
    now = clock()
    match = re.fullmatch(r"https://([a-f0-9]{32})(?:\.(?:eu|fedramp|us))?\.r2\.cloudflarestorage\.com/?", endpoint)
    outside_existing_key = item.get("scope_probe_key")
    # Distinguish forbidden from a 403 for a missing object under a no-list session.
    if (not match or not outside_existing_key or outside_existing_key.startswith(_prefix(day))
            or read_store.bucket != BUCKET
            or not all(isinstance(v, str) and v.strip() for v in (parent_access_key_id, api_token))
            or type(ttl_seconds) is not int or not 1 <= ttl_seconds <= MAX_SESSION_SECONDS
            or day != now.astimezone(ISTANBUL).date() or now >= evidence.stamp(item["kickoff"])):
        raise PermissionError("PILOT_TEMP_CREDENTIALS_UNVERIFIED")
    try:
        if read_store.head_object(outside_existing_key) is None:
            raise ValueError("Missing scope probe object")
    except READBACK_ERRORS:
        raise PermissionError("PILOT_SCOPE_PROBE_REFERENCE_UNVERIFIED") from None
    now = clock()
    ttl = min(ttl_seconds, int((evidence.stamp(item["kickoff"]) - now).total_seconds()))
    if ttl < 1:
        raise PermissionError("PILOT_TEMP_CREDENTIALS_EXPIRED")
    try:
        with httpx.Client(timeout=5, follow_redirects=False, trust_env=False, transport=transport) as client:
            response = client.post(
                f"https://api.cloudflare.com/client/v4/accounts/{match[1]}/r2/temp-access-credentials",
                headers={"Authorization": f"Bearer {api_token}"},
                json={"bucket": BUCKET, "parentAccessKeyId": parent_access_key_id, "ttlSeconds": ttl,
                      "objects": [item["key"]], "actions": list(ACTIONS)},
            )
            response.raise_for_status()
            payload = response.json()
        if payload.get("success") is not True:
            raise ValueError("Invalid issuer response")
        result = payload["result"]
        access, secret, session = (result[field] for field in ("accessKeyId", "secretAccessKey", "sessionToken"))
        if not all(isinstance(value, str) and value.strip() for value in (access, secret, session)):
            raise ValueError("Incomplete issuer response")
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        raise PermissionError("PILOT_TEMP_ISSUER_ACTION_SCOPE_UNVERIFIED") from None
    cfg = SimpleNamespace(r2_configured=True, r2_bucket=BUCKET, r2_endpoint=endpoint,
                          r2_region="auto", r2_access_key_id=access, r2_secret_access_key=secret)
    store = R2ObjectStore(settings=cfg, session_token=session, client_config=Config(
        connect_timeout=2, read_timeout=3, retries={"total_max_attempts": 1},
    ))
    expires = now + timedelta(seconds=ttl)
    try:
        if clock() >= expires:
            raise PermissionError("PILOT_TEMP_CREDENTIALS_EXPIRED")
        if not _denied(lambda: store.head_object(outside_existing_key)) or not _denied(
                lambda: store.list_objects_bounded(_prefix(day), 1)):
            raise PermissionError("PILOT_TEMP_SCOPE_PROBE_FAILED")
    except READBACK_ERRORS:
        store.client.close()
        raise PermissionError("PILOT_TEMP_SCOPE_PROBE_FAILED") from None
    return ExactObjectWriter(store, item["key"], item["sha256"], expires, verified_scope=_VERIFIED_SCOPE,
                             remaining_reads=MAX_READS - planned["r2_reads"] - 3)



def _b64url(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def local_exact_object_session(planned, read_store, *,
                               endpoint, parent_access_key_id,
                               parent_secret_access_key,
                               approved_key, approved_sha256,
                               clock=None, ttl_seconds=900,
                               s3_factory=None):
    """Cloudflare-documented local JWT signing; *never* broad API permissions.

    Cloudflare's API does not yet support action arrays. Local signing permits
    exact-object action gates. Parent token is supplied in-memory by operator.
    No live S3 PUT occurs in this function.
    """
    clock = clock or _clock
    day, item = _object(planned)
    _require_approval(item, approved_key, approved_sha256)
    now = clock()
    match = re.fullmatch(
        r"https://([a-f0-9]{32})(?:\\.(?:eu|fedramp|us))?\\.r2\\.cloudflarestorage\\.com/?",
        endpoint)
    outside_key = item.get("scope_probe_key")
    if (not match or not outside_key or outside_key.startswith(_prefix(day))
            or read_store.bucket != BUCKET
            or not all(isinstance(v, str) and v.strip() for v in
                       (parent_access_key_id, parent_secret_access_key))
            or type(ttl_seconds) is not int or not 1 <= ttl_seconds <= MAX_SESSION_SECONDS
            or day != now.astimezone(ISTANBUL).date()
            or now >= evidence.stamp(item["kickoff"])):
        raise PermissionError("PILOT_TEMP_CREDENTIALS_UNVERIFIED")
    try:
        if read_store.head_object(outside_key) is None:
            raise PermissionError("PILOT_SCOPE_PROBE_REFERENCE_UNVERIFIED")
    except READBACK_ERRORS:
        raise PermissionError("PILOT_SCOPE_PROBE_REFERENCE_UNVERIFIED") from None
    ttl = min(ttl_seconds, int((evidence.stamp(item["kickoff"]) - clock()).total_seconds()))
    if ttl < 1:
        raise PermissionError("PILOT_TEMP_CREDENTIALS_EXPIRED")
    issued_at = int(time.time())
    payload = {
        "bucket": BUCKET,
        "actions": list(ACTIONS),
        "paths": {"prefixPaths": [], "objectPaths": [item["key"]]},
        "iss": parent_access_key_id,
        "sub": match[1],
        "aud": endpoint.removeprefix("https://").rstrip("/"),
        "iat": issued_at,
        "exp": issued_at + ttl,
    }
    header = {"alg": "HS256", "typ": "JWT"}
    enc = lambda value: _b64url(json.dumps(
        value, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signing_input = enc(header) + "." + enc(payload)
    signature = hmac.new(parent_secret_access_key.encode("utf-8"),
                         signing_input.encode("ascii"), hashlib.sha256).digest()
    jwt = signing_input + "." + _b64url(signature)
    temporary_secret = hashlib.sha256(jwt.encode("ascii")).hexdigest()
    session_token = base64.b64encode(("jwt/" + jwt).encode("ascii")).decode("ascii")
    cfg = SimpleNamespace(
        r2_configured=True, r2_bucket=BUCKET, r2_endpoint=endpoint,
        r2_region="auto", r2_access_key_id=parent_access_key_id,
        r2_secret_access_key=temporary_secret)
    builder = s3_factory or R2ObjectStore
    store = builder(settings=cfg, session_token=session_token,
                    client_config=Config(connect_timeout=2, read_timeout=3,
                                         retries={"total_max_attempts": 1}))
    expires = now + timedelta(seconds=ttl)
    try:
        if clock() >= expires or not _denied(lambda: store.head_object(outside_key)) or not _denied(
                lambda: store.list_objects_bounded(_prefix(day), 1)):
            raise PermissionError("PILOT_TEMP_SCOPE_PROBE_FAILED")
    except READBACK_ERRORS:
        store.client.close()
        raise PermissionError("PILOT_TEMP_SCOPE_PROBE_FAILED") from None
    except PermissionError:
        store.client.close()
        raise
    return ExactObjectWriter(store, item["key"], item["sha256"], expires,
                             verified_scope=_VERIFIED_SCOPE,
                             remaining_reads=MAX_READS - planned["r2_reads"] - 3)


def _fresh_fixture(fixture):
    with OpenLigaDBProvider(max_retries=1, timeout_seconds=4) as provider:
        return provider.get_match(fixture["source_match_id"])


def apply_exact_plan(planned, scratch, writer, *, approved_key, approved_sha256, clock=None,
                     fixture_reader=_fresh_fixture):
    """Publish no prediction. Append only the separately approved evidence bytes."""
    clock = clock or _clock
    day, item = _object(planned)
    key, checksum = item["key"], item["sha256"]
    _require_approval(item, approved_key, approved_sha256)
    if (not isinstance(writer, ExactObjectWriter) or writer.bucket != BUCKET
            or writer.key != key or writer.sha256 != checksum or type(scratch) is not InMemoryObjectStore
            or day != clock().astimezone(ISTANBUL).date()):
        raise PermissionError("PILOT_NOT_AUTHORIZED")
    writer._check(key, clock())
    record, _ = evidence.read_snapshot(scratch, key, clock(), expected_sha=checksum)
    fixture = record["inputs"]["fixture"]
    if (fixture["league_id"] != LEAGUE or fixture["id"] != item["match_id"]
            or fixture["date"] != day.isoformat() or evidence.evidence_key(record) != key
            or evidence.stamp(fixture["kickoff_time"]) != evidence.stamp(item["kickoff"])):
        raise PermissionError("PILOT_OBJECT_GRANT_INVALID")
    kickoff = evidence.stamp(fixture["kickoff_time"])
    if clock() >= kickoff:
        raise PermissionError("PILOT_PREMATCH_WINDOW_CLOSED")
    try:
        fresh = fixture_reader(fixture)
        if (not fresh or fresh["status"] != "SCHEDULED" or fresh["score"] is not None
                or fresh["league_id"] != LEAGUE or fresh["season"] != fixture["season"]
                or fresh["provider_match_id"] != fixture["source_match_id"]
                or fixture_pair(fresh, LEAGUE) != fixture_pair(fixture, LEAGUE)
                or evidence.stamp(fresh["start_time"]) != kickoff
                or fresh["source_payload_sha256"] != fixture["source_sha256"]):
            raise ValueError("Fixture changed")
    except (*READBACK_ERRORS, ProviderError):
        raise PermissionError("PILOT_FRESH_KICKOFF_UNVERIFIED") from None
    if clock() >= kickoff:
        raise PermissionError("PILOT_PREMATCH_WINDOW_CLOSED")

    item_result = {"key": key, "sha256": checksum}
    try:
        writer._put_approved_bytes(key, evidence.canonical(record), approved_sha256=approved_sha256, clock=clock)
        put = "CONDITIONAL_PUT_ACCEPTED"
    except FileExistsError:
        put = "ALREADY_EXISTS"
    except ClientError as exc:
        # A rejection is distinguishable from a lost response. Both require a new decision.
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)
        put = "PUT_REJECTED" if 400 <= status < 500 else "PUT_OUTCOME_UNKNOWN"
    except PermissionError:
        raise
    except (BotoCoreError, OSError):
        put = "PUT_OUTCOME_UNKNOWN"
    item_result["put"] = put
    if put in ("CONDITIONAL_PUT_ACCEPTED", "ALREADY_EXISTS"):
        try:
            writer._check(key, clock())
            stored, receipt = evidence.verified_json(writer, key, expected_sha=checksum)
            seen = clock()
            upper = evidence.stamp(receipt["archived_at"])
            if evidence.stamp(receipt["last_modified"]) > seen or upper >= kickoff:
                raise ValueError("PILOT_STORAGE_TIME_UNVERIFIED")
            # Successful GET proves existence by seen even when the S3 upper bound
            # rolls into the next second. The stricter bound still applies to kickoff.
            evidence.validate_snapshot(stored, key, seen, receipt={
                **receipt, "archived_at": min(upper, seen).isoformat(),
            })
            if stored != record:
                raise ValueError("PILOT_CONTENT_CONFLICT")
            item_result.update(archived_at=receipt["archived_at"], last_modified=receipt["last_modified"],
                               result="CREATED" if put == "CONDITIONAL_PUT_ACCEPTED" else "IDEMPOTENT_REUSED")
        except READBACK_ERRORS:
            item_result["result"] = "CONTENT_OR_READBACK_UNVERIFIED" if put == "ALREADY_EXISTS" else "PARTIAL_READBACK_UNVERIFIED"
    else:
        item_result["result"] = put
    return {"mode": "APPEND_ONLY_PILOT", "league": LEAGUE, "day": day.isoformat(), "objects": [item_result],
            "counts": {item_result["result"]: 1}, "sql_writes": 0, "groq_calls": 0,
            "retention_delete": False, "prediction_publication": False}


def plan_settlement(planned, read_store, *, clock=None, fixture_loader=None):
    day, item = _object(planned)
    clock = clock or _clock
    if clock() <= evidence.stamp(item["kickoff"]):
        raise ValueError("PILOT_SETTLEMENT_BEFORE_KICKOFF")
    options = {"league": LEAGUE, "max_matches": 1, "max_reads": MAX_READS, "max_groq_calls": 0,
               "settle": True, "clock": clock, "settlement_evidence": (item["key"], item["sha256"])}
    if fixture_loader is not None:
        options["fixture_loader"] = fixture_loader
    return run_dry(day, read_store, **options)


def load_plan(output_dir, *, clock=None):
    """Recover the exact reviewed bytes without regenerating the approved SHA."""
    clock = clock or _clock
    with (output_dir / "plan.json").open("rb") as file:
        report = json.loads(file.read(evidence.MAX_BYTES + 1))
    _, item = _object(report)
    with (output_dir / "snapshot.json").open("rb") as file:
        body = file.read(evidence.MAX_BYTES + 1)
    if len(body) > evidence.MAX_BYTES or evidence.digest(body) != item["sha256"]:
        raise ValueError("PILOT_APPROVED_BYTES_MISMATCH")
    evidence.validate_snapshot(json.loads(body), item["key"], clock())
    scratch = InMemoryObjectStore()
    scratch.put_object_if_absent(item["key"], body, content_type="application/json",
                                 metadata={"sha256": item["sha256"]})
    return report, scratch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", type=date.fromisoformat, default=_clock().date())
    parser.add_argument("--provider-match-id")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    cfg = Settings(_env_file=None, **{
        name: os.getenv(f"DAILY_ANALYSIS_READ_{name.upper()}") or None
        for name in ("r2_endpoint", "r2_bucket", "r2_access_key_id", "r2_secret_access_key")
    })
    if not cfg.r2_configured:
        parser.exit(2, "Dedicated read archive configuration required.\n")
    store = R2ObjectStore(settings=cfg, client_config=Config(
        connect_timeout=2, read_timeout=3, retries={"total_max_attempts": 1}, max_pool_connections=16,
    ))
    try:
        report, scratch = plan(args.day, store, provider_match_id=args.provider_match_id)
    finally:
        store.client.close()
    args.output_dir.mkdir(parents=True, exist_ok=False)
    (args.output_dir / "plan.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if report["objects"]:
        (args.output_dir / "snapshot.json").write_bytes(scratch.get_object(report["objects"][0]["key"]))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["objects"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
