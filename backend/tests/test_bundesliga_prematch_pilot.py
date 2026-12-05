"""Isolated provider policy, exact grant, and append-only receipt contract."""
from datetime import timedelta
from io import BytesIO
import base64
import hashlib
import hmac
import json

from botocore.exceptions import ClientError, EndpointConnectionError
import httpx
import pytest

from app.analysis import prematch_evidence as evidence
from app.jobs import bundesliga_prematch_pilot as pilot
from app.storage.r2 import InMemoryObjectStore
from test_prematch_evidence import NOW, KICKOFF, capture, clock, timed


def access_denied(action):
    return ClientError({"ResponseMetadata": {"HTTPStatusCode": 403}, "Error": {"Code": "AccessDenied"}}, action)


class ScopedS3:
    def __init__(self, clock):
        self.clock = clock
        self.memory = InMemoryObjectStore()
        self.calls = []
        self.allow_outside = False
        self.allow_list = False
        self.fail_get = False
        self.fail_put = False
        self.after_put = None
        self.closed = False

    def close(self):
        self.closed = True

    def head_object(self, **_):
        self.calls.append("HEAD")
        if self.allow_outside:
            return {"ContentLength": 2, "Metadata": {}, "LastModified": self.clock[0]}
        raise access_denied("HeadObject")

    def list_objects_v2(self, **_):
        self.calls.append("LIST")
        if self.allow_list:
            return {"Contents": []}
        raise access_denied("ListObjectsV2")

    def put_object(self, *, Bucket, Key, Body, ContentType, Metadata, IfNoneMatch):
        assert Bucket == evidence.BUCKET and IfNoneMatch == "*"
        self.calls.append("PUT")
        if self.fail_put:
            raise EndpointConnectionError(endpoint_url="https://example.invalid")
        try:
            self.memory.put_object_if_absent(Key, Body, content_type=ContentType, metadata=Metadata)
        except FileExistsError:
            raise ClientError({"ResponseMetadata": {"HTTPStatusCode": 412}}, "PutObject") from None
        if self.after_put:
            self.after_put(Key)
        return {}

    def get_object(self, *, Bucket, Key):
        assert Bucket == evidence.BUCKET
        self.calls.append("GET")
        if self.fail_get:
            raise EndpointConnectionError(endpoint_url="https://example.invalid")
        info = self.memory.head_object(Key)
        return {"Body": BytesIO(self.memory.get_object(Key)), "ContentLength": info.size,
                "Metadata": info.metadata, "LastModified": info.last_modified.replace(microsecond=0)}


@pytest.fixture
def prepared(clock, monkeypatch):
    def dry_run(day, source, **options):
        assert options["league"] == "de.bl1" and options["max_matches"] == 1
        assert options["max_reads"] == 296 and options["max_groq_calls"] == 0
        evidence.save_snapshot(options["output"], capture(timed(), clock), clock=lambda: clock[0])
        return {"blocked_leagues": [], "skipped": {}, "sources": [],
                "metrics": {"r2_operations": {"get": 1}}}

    monkeypatch.setattr(pilot, "run_dry", dry_run)
    read_source = InMemoryObjectStore()
    read_source.bucket = evidence.BUCKET
    report, scratch = pilot.plan(NOW.date(), read_source, clock=lambda: clock[0])
    item, = report["objects"]
    read_source.put_object(item["scope_probe_key"], b"known", content_type="application/octet-stream")
    return report, scratch, read_source


def issue(prepared, clock, monkeypatch, *, s3=None, ttl=120, status=200, capture=None,
          api_token="fixture-api", approval=None):
    report, _, source = prepared
    item, = report["objects"]
    s3 = s3 or ScopedS3(clock)
    requests = [] if capture is None else capture

    def api(request):
        requests.append(request)
        assert request.url.host == "api.cloudflare.com"
        assert request.url.path == "/client/v4/accounts/" + "a" * 32 + "/r2/temp-access-credentials"
        payload = json.loads(request.content)
        assert payload == {"bucket": evidence.BUCKET, "parentAccessKeyId": "fixture-parent",
                           "ttlSeconds": ttl, "objects": [item["key"]],
                           "actions": ["GetObject", "HeadObject", "PutObject"]}
        return httpx.Response(status, json={"success": status == 200, "result": {
            "accessKeyId": "fixture-access", "secretAccessKey": "fixture-secret", "sessionToken": "fixture-session",
        }})

    def fake_client(service, **kwargs):
        assert service == "s3" and kwargs["aws_session_token"] == "fixture-session"
        return s3

    monkeypatch.setattr("app.storage.r2.boto3.client", fake_client)
    if approval is None:
        approval = {"approved_key": item["key"], "approved_sha256": item["sha256"]}
    writer = pilot.writer_with_temporary_credentials(
        report, source, endpoint="https://" + "a" * 32 + ".r2.cloudflarestorage.com",
        parent_access_key_id="fixture-parent", api_token=api_token, clock=lambda: clock[0],
        ttl_seconds=ttl, transport=httpx.MockTransport(api), **approval)
    return writer, s3


@pytest.mark.parametrize("case", ["missing", "wrong_key", "wrong_sha", "missing_token"])
def test_issuance_rejects_missing_approval_or_token_before_network(prepared, clock, monkeypatch, case):
    report, _, source = prepared
    item, = report["objects"]
    approval = {"approved_key": item["key"], "approved_sha256": item["sha256"]}
    if case == "missing":
        approval = {}
    elif case == "wrong_key":
        approval["approved_key"] = item["key"] + ".other"
    elif case == "wrong_sha":
        approval["approved_sha256"] = "f" * 64
    monkeypatch.setattr(source, "head_object", lambda *_: pytest.fail("Unexpected R2 HEAD"))
    requests = []
    error = "PILOT_TEMP_CREDENTIALS_UNVERIFIED" if case == "missing_token" else "PILOT_NOT_AUTHORIZED"
    with pytest.raises(PermissionError, match=error):
        issue(prepared, clock, monkeypatch, capture=requests, approval=approval,
              api_token="" if case == "missing_token" else "fixture-api")
    assert not requests


def test_issuance_rechecks_kickoff_after_reference_head(prepared, clock, monkeypatch):
    report, _, source = prepared
    head = source.head_object

    def head_at_kickoff(key):
        clock[0] = evidence.stamp(report["objects"][0]["kickoff"])
        return head(key)

    monkeypatch.setattr(source, "head_object", head_at_kickoff)
    requests = []
    with pytest.raises(PermissionError, match="PILOT_TEMP_CREDENTIALS_EXPIRED"):
        issue(prepared, clock, monkeypatch, capture=requests)
    assert not requests


def fresh(fixture):
    return {**fixture, "status": "SCHEDULED", "score": None, "provider_match_id": fixture["source_match_id"],
            "start_time": fixture["kickoff_time"], "source_payload_sha256": fixture["source_sha256"]}


def apply(prepared, writer, clock, **kwargs):
    report, scratch, _ = prepared
    item, = report["objects"]
    return pilot.apply_exact_plan(report, scratch, writer, **{
        "approved_key": item["key"], "approved_sha256": item["sha256"],
        "clock": lambda: clock[0], "fixture_reader": fresh, **kwargs,
    })


def test_plan_exact_bytes_and_local_reload(prepared, clock, tmp_path):
    report, memory, _ = prepared
    item, = report["objects"]
    assert report["mode"] == "PLAN_ONLY" and report["persisted"] == 0
    assert report["sql_writes"] == report["groq_calls"] == 0
    assert item["league"] == "de.bl1" and item["match_id"] == "openligadb:35"
    assert item["licence"] == "ODbL-1.0" and item["calibration_status"] == "MODEL_NOT_CALIBRATED"
    (tmp_path / "plan.json").write_text(json.dumps(report), encoding="utf-8")
    (tmp_path / "snapshot.json").write_bytes(memory.get_object(item["key"]))
    _, restored = pilot.load_plan(tmp_path, clock=lambda: clock[0])
    assert evidence.digest(restored.get_object(item["key"])) == item["sha256"]
    (tmp_path / "snapshot.json").write_bytes(b"different")
    with pytest.raises(ValueError, match="APPROVED_BYTES_MISMATCH"):
        pilot.load_plan(tmp_path, clock=lambda: clock[0])


@pytest.mark.parametrize("limit", [0, 2, 3, True])
def test_first_run_cannot_be_expanded(clock, limit):
    with pytest.raises(ValueError, match="SCOPE_INVALID"):
        pilot.plan(NOW.date(), InMemoryObjectStore(), clock=lambda: clock[0], max_matches=limit)


def test_successful_put_and_idempotent_exact_retry(prepared, clock, monkeypatch):
    writer, client = issue(prepared, clock, monkeypatch)
    assert client.calls == ["HEAD", "LIST"]
    first = apply(prepared, writer, clock)
    second = apply(prepared, writer, clock)
    assert first["counts"] == {"CREATED": 1} and second["counts"] == {"IDEMPOTENT_REUSED": 1}
    assert evidence.stamp(first["objects"][0]["last_modified"]) == NOW.replace(microsecond=0)
    assert first["sql_writes"] == first["groq_calls"] == 0
    assert len(client.memory.list_objects()) == 1


@pytest.mark.parametrize("outside, listing", [(True, False), (False, True)])
def test_scope_probe_never_accepts_broader_session(prepared, clock, monkeypatch, outside, listing):
    s3 = ScopedS3(clock)
    s3.allow_outside, s3.allow_list = outside, listing
    with pytest.raises(PermissionError, match="SCOPE_PROBE_FAILED"):
        issue(prepared, clock, monkeypatch, s3=s3)
    assert s3.closed and "PUT" not in s3.calls


def test_action_rejection_never_falls_back_to_broad_scope(prepared, clock, monkeypatch):
    requests = []
    with pytest.raises(PermissionError, match="ISSUER_ACTION_SCOPE_UNVERIFIED"):
        issue(prepared, clock, monkeypatch, status=400, capture=requests)
    assert len(requests) == 1


def test_known_outside_probe_must_exist(prepared, clock, monkeypatch):
    report, _, source = prepared
    source.delete_object(report["objects"][0]["scope_probe_key"])
    calls = []
    with pytest.raises(PermissionError, match="PROBE_REFERENCE_UNVERIFIED"):
        issue(prepared, clock, monkeypatch, capture=calls)
    assert not calls


def test_wrong_object_and_unapproved_sha_rejected_before_put(prepared, clock, monkeypatch):
    writer, client = issue(prepared, clock, monkeypatch)
    with pytest.raises(PermissionError, match="OBJECT_SCOPE_MISMATCH"):
        writer._put_approved_bytes("wrong/folder/test.json", b"wrong", approved_sha256=writer.sha256, clock=lambda: clock[0])
    with pytest.raises(PermissionError, match="NOT_AUTHORIZED"):
        apply(prepared, writer, clock, approved_sha256="f" * 64)
    with pytest.raises(PermissionError, match="NOT_AUTHORIZED"):
        apply(prepared, writer, clock, approved_key="wrong/folder/test.json")
    assert "PUT" not in client.calls


@pytest.mark.parametrize(("change", "expected"), [
    ({"provider_match_id": "99"}, "FRESH_KICKOFF_UNVERIFIED"),
    ({"source_payload_sha256": "f" * 64}, "FRESH_KICKOFF_UNVERIFIED"),
    ({"status": "FINISHED"}, "FRESH_KICKOFF_UNVERIFIED"),
    ({"start_time": KICKOFF + timedelta(minutes=1)}, "FRESH_KICKOFF_UNVERIFIED"),
])
def test_rechecks_confirmed_kickoff_and_source_before_put(prepared, clock, monkeypatch, change, expected):
    writer, client = issue(prepared, clock, monkeypatch)
    with pytest.raises(PermissionError, match=expected):
        apply(prepared, writer, clock, fixture_reader=lambda fixture: {**fresh(fixture), **change})
    assert "PUT" not in client.calls


def test_expired_credentials_rejected(prepared, clock, monkeypatch):
    writer, client = issue(prepared, clock, monkeypatch, ttl=1)
    clock[0] += timedelta(seconds=1)
    with pytest.raises(PermissionError, match="TEMP_CREDENTIALS_EXPIRED"):
        apply(prepared, writer, clock)
    assert "PUT" not in client.calls


def test_kickoff_can_cross_during_fresh_check_and_prevents_put(prepared, clock, monkeypatch):
    clock[0] = KICKOFF - timedelta(minutes=1)
    writer, client = issue(prepared, clock, monkeypatch, ttl=60)

    def delayed(fixture):
        clock[0] = KICKOFF
        return fresh(fixture)

    with pytest.raises(PermissionError, match="PREMATCH_WINDOW_CLOSED"):
        apply(prepared, writer, clock, fixture_reader=delayed)
    assert "PUT" not in client.calls


@pytest.mark.parametrize(("failure", "expected"), [
    ("get", "PARTIAL_READBACK_UNVERIFIED"), ("put", "PUT_OUTCOME_UNKNOWN"), ("late-storage", "PARTIAL_READBACK_UNVERIFIED"),
])
def test_write_and_readback_failures_distinguished(prepared, clock, monkeypatch, failure, expected):
    writer, client = issue(prepared, clock, monkeypatch)
    client.fail_get = failure == "get"
    client.fail_put = failure == "put"
    if failure == "late-storage":
        client.after_put = lambda key: client.memory._last_modified.__setitem__(key, KICKOFF)
    assert apply(prepared, writer, clock)["counts"] == {expected: 1}
    assert len(client.memory.list_objects()) == (failure != "put")


def test_same_key_different_bytes_conflict_is_left_untouched(prepared, clock, monkeypatch):
    report, _, _ = prepared
    item, = report["objects"]
    writer, client = issue(prepared, clock, monkeypatch)
    client.memory.put_object(item["key"], b"different", content_type="application/json",
                             metadata={"sha256": evidence.digest(b"different")})
    assert apply(prepared, writer, clock)["counts"] == {"CONTENT_OR_READBACK_UNVERIFIED": 1}
    assert client.memory.get_object(item["key"]) == b"different"


def test_settlement_locks_to_exact_prematch_key_and_sha(prepared, clock, monkeypatch):
    report, _, source = prepared
    item, = report["objects"]
    with pytest.raises(ValueError, match="SETTLEMENT_BEFORE_KICKOFF"):
        pilot.plan_settlement(report, source, clock=lambda: clock[0])
    clock[0] = KICKOFF + timedelta(hours=2)

    def dry_run(day, read_store, **options):
        assert options["settle"] and options["league"] == "de.bl1" and options["max_matches"] == 1
        assert options["settlement_evidence"] == (item["key"], item["sha256"])
        assert read_store is source
        return {"mode": "SETTLEMENT_DRY_RUN"}

    monkeypatch.setattr(pilot, "run_dry", dry_run)
    assert pilot.plan_settlement(report, source, clock=lambda: clock[0])["mode"] == "SETTLEMENT_DRY_RUN"


def test_local_signed_session_exact_object_actions_no_broad_scope(prepared, clock, monkeypatch):
    report, _, source = prepared
    item, = report["objects"]
    s3 = ScopedS3(clock)
    captured = {}

    def fake_client(service, **kwargs):
        captured.update(kwargs)
        assert service == "s3"
        return s3

    monkeypatch.setattr("app.storage.r2.boto3.client", fake_client)
    writer = pilot.local_exact_object_session(
        report, source, endpoint="https://" + "a" * 32 + ".r2.cloudflarestorage.com",
        parent_access_key_id="fixture-parent",
        parent_secret_access_key="local-test-parent-secret",
        approved_key=item["key"], approved_sha256=item["sha256"],
        clock=lambda: clock[0], ttl_seconds=120)
    assert writer.key == item["key"]
    assert captured["aws_access_key_id"] == "fixture-parent"
    token = base64.b64decode(captured["aws_session_token"]).decode("ascii")
    assert token.startswith("jwt/")
    jwt = token.removeprefix("jwt/")
    head, encoded, signed = jwt.split(".")
    def unpack(part):
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    claims = unpack(encoded)
    assert claims["bucket"] == evidence.BUCKET
    assert claims["actions"] == ["GetObject", "HeadObject", "PutObject"]
    assert "scope" not in claims
    assert claims["paths"] == {"prefixPaths": [], "objectPaths": [item["key"]]}
    assert claims["exp"] - claims["iat"] == 120
    assert claims["iss"] == "fixture-parent"
    signature = hmac.new(b"local-test-parent-secret", (head+"."+encoded).encode(), hashlib.sha256).digest()
    assert base64.urlsafe_b64decode(signed + "=" * (-len(signed) % 4)) == signature
    assert captured["aws_secret_access_key"] == hashlib.sha256(jwt.encode()).hexdigest()
    assert "PUT" not in s3.calls
    assert apply(prepared, writer, clock)["counts"] == {"CREATED": 1}


def test_local_signing_does_not_accept_broad_scope_or_missing_approval(prepared, clock, monkeypatch):
    report, _, source = prepared
    item, = report["objects"]
    called = []
    monkeypatch.setattr("app.storage.r2.boto3.client", lambda *a, **k: called.append(k))
    with pytest.raises(PermissionError, match="PILOT_NOT_AUTHORIZED"):
        pilot.local_exact_object_session(
            report, source, endpoint="https://" + "a" * 32 + ".r2.cloudflarestorage.com",
            parent_access_key_id="fixture-parent", parent_secret_access_key="test-secret",
            approved_key=item["key"], approved_sha256="0" * 64, clock=lambda: clock[0])
    with pytest.raises(PermissionError, match="PILOT_TEMP_CREDENTIALS_UNVERIFIED"):
        pilot.local_exact_object_session(
            report, source, endpoint="https://" + "a" * 32 + ".r2.cloudflarestorage.com",
            parent_access_key_id="fixture-parent", parent_secret_access_key="test-secret",
            approved_key=item["key"], approved_sha256=item["sha256"],
            ttl_seconds=3600, clock=lambda: clock[0])
    assert called == []
