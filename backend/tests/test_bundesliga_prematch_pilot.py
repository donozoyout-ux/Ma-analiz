"""Guardrail tests for the manual Bundesliga single-day append-only pilot."""
from datetime import timedelta
from types import SimpleNamespace

import pytest

from app.analysis import prematch_evidence as evidence
from app.jobs import bundesliga_prematch_pilot as pilot
from app.storage.r2 import InMemoryObjectStore, R2ObjectStore
from test_prematch_evidence import NOW, KICKOFF, capture, clock, timed


class FakeScopedR2(R2ObjectStore):
    """No network, but exercises the exact same R2-only approval path."""
    def __init__(self):
        self.bucket = evidence.BUCKET
        self.memory = InMemoryObjectStore()
        self._pilot_session_scoped = True
        self._pilot_scope_prefix = evidence.scope_prefix(
            evidence.EVIDENCE, pilot.LEAGUE, "2026-2027", NOW.date().isoformat())

    def put_object_if_absent(self, *args, **kwargs):
        return self.memory.put_object_if_absent(*args, **kwargs)

    def head_object(self, key):
        return self.memory.head_object(key)

    def get_object_with_info(self, key, limit):
        data = self.memory.get_object_bounded(key, limit)
        return data, self.memory.head_object(key)


def made_plan(clock, monkeypatch):
    def dry_run(day, source, **options):
        record = capture(timed(), clock)
        evidence.save_snapshot(options["output"], record, clock=lambda: clock[0])
        return {
            "day": day.isoformat(), "blocked_leagues": [],
            "skipped": {}, "sources": [], "metrics": {"r2_operations": {"get": 0}},
        }
    monkeypatch.setattr(pilot, "run_dry", dry_run)
    return pilot.plan(NOW.date(), InMemoryObjectStore(),
                      clock=lambda: clock[0], max_matches=2)


def test_plan_is_offline_and_uses_one_verified_match(clock, monkeypatch):
    result, memory = made_plan(clock, monkeypatch)
    assert result["mode"] == "PLAN_ONLY" and result["persisted"] == 0
    assert len(result["objects"]) == 1
    item = result["objects"][0]
    assert item["league"] == "de.bl1" and item["match_id"] == "openligadb:35"
    assert item["key"].startswith("prematch-evidence/v1/")
    record, receipt = evidence.read_snapshot(memory, item["key"], clock[0])
    assert receipt["sha256"] == item["sha256"]
    assert item["exact_object_approval"] == evidence.fingerprint(
        {"key": item["key"], "sha256": item["sha256"]})


def test_rejects_wrong_day_and_out_of_scope_count(clock):
    with pytest.raises(ValueError, match="PILOT_SCOPE_INVALID"):
        pilot.plan(NOW.date() - timedelta(days=1), InMemoryObjectStore(),
                   clock=lambda: clock[0])
    with pytest.raises(ValueError, match="PILOT_SCOPE_INVALID"):
        pilot.plan(NOW.date(), InMemoryObjectStore(),
                   clock=lambda: clock[0], max_matches=4)


def test_persistence_needs_explicit_scoped_writer_and_exact_grants(clock, monkeypatch):
    plan, memory = made_plan(clock, monkeypatch)
    writer = FakeScopedR2()
    approvals = {x["key"]: x["exact_object_approval"] for x in plan["objects"]}
    with pytest.raises(PermissionError, match="PILOT_NOT_AUTHORIZED"):
        pilot.apply_exact_plan(plan, memory, writer, approvals=approvals,
                               clock=lambda: clock[0])
    assert writer.memory.list_objects() == []
    with pytest.raises(PermissionError, match="PILOT_OBJECT_GRANT_INVALID"):
        pilot.apply_exact_plan(plan, memory, writer,
                               approvals={list(approvals)[0]: "f" * 64},
                               clock=lambda: clock[0],
                               scoped_credentials_verified=True)
    assert writer.memory.list_objects() == []
    first = pilot.apply_exact_plan(plan, memory, writer, approvals=approvals,
                                   clock=lambda: clock[0],
                                   scoped_credentials_verified=True)
    assert first["counts"] == {"CREATED": 1}
    second = pilot.apply_exact_plan(plan, memory, writer, approvals=approvals,
                                    clock=lambda: clock[0],
                                    scoped_credentials_verified=True)
    assert second["counts"] == {"IDEMPOTENT_REUSED": 1}
    assert len(writer.memory.list_objects()) == 1


def test_never_writes_after_kickoff(clock, monkeypatch):
    plan, memory = made_plan(clock, monkeypatch)
    writer = FakeScopedR2()
    clock[0] = KICKOFF
    with pytest.raises(PermissionError, match="PILOT_OBJECT_GRANT_INVALID"):
        pilot.apply_exact_plan(plan, memory, writer,
                               approvals={x["key"]: x["exact_object_approval"]
                                          for x in plan["objects"]},
                               clock=lambda: clock[0],
                               scoped_credentials_verified=True)
    assert writer.memory.list_objects() == []


def test_never_writes_cross_day_or_with_extra_grants(clock, monkeypatch):
    plan, memory = made_plan(clock, monkeypatch)
    writer = FakeScopedR2()
    grants = {x["key"]: x["exact_object_approval"] for x in plan["objects"]}
    with pytest.raises(PermissionError, match="PILOT_NOT_AUTHORIZED"):
        pilot.apply_exact_plan(plan, memory, writer,
                               approvals={**grants, "another-key": "a" * 64},
                               clock=lambda: clock[0], scoped_credentials_verified=True)
    with pytest.raises(PermissionError, match="PILOT_NOT_AUTHORIZED"):
        pilot.apply_exact_plan({**plan, "day": "2026-12-06"}, memory, writer,
                               approvals=grants, clock=lambda: clock[0],
                               scoped_credentials_verified=True)
    assert writer.memory.list_objects() == []


def test_scoped_writer_requires_session_token_and_exact_date(monkeypatch):
    from types import SimpleNamespace
    created = []

    def fake_client(service, **kwargs):
        created.append((service, kwargs))
        return SimpleNamespace()

    monkeypatch.setattr("app.storage.r2.boto3.client", fake_client)
    url = "https://example.r2.cloudflarestorage.com"
    prefix = evidence.scope_prefix(evidence.EVIDENCE, pilot.LEAGUE,
                                   "2026-2027", NOW.date().isoformat())
    with pytest.raises(PermissionError, match="PILOT_TEMP_CREDENTIALS_UNVERIFIED"):
        pilot.writer_with_temporary_credentials(
            day=NOW.date(), endpoint=url, access_key_id="test-access",
            secret_access_key="test-secret", session_token="", verified_prefix=prefix)
    with pytest.raises(PermissionError, match="PILOT_TEMP_CREDENTIALS_UNVERIFIED"):
        pilot.writer_with_temporary_credentials(
            day=NOW.date(), endpoint=url, access_key_id="test-access",
            secret_access_key="test-secret", session_token="fake-session", verified_prefix="other/")
    assert not created
    writer = pilot.writer_with_temporary_credentials(
        day=NOW.date(), endpoint=url, access_key_id="test-access",
        secret_access_key="test-secret", session_token="fake-session", verified_prefix=prefix)
    assert writer._pilot_scope_prefix == prefix
    assert created[0][1]["aws_session_token"] == "fake-session"
    assert created[0][1]["aws_access_key_id"] == "test-access"


def test_writer_without_validated_session_markers_rejected(clock, monkeypatch):
    planned, memory = made_plan(clock, monkeypatch)
    writer = FakeScopedR2()
    del writer._pilot_session_scoped
    grants = {x["key"]: x["exact_object_approval"] for x in planned["objects"]}
    with pytest.raises(PermissionError, match="PILOT_NOT_AUTHORIZED"):
        pilot.apply_exact_plan(planned, memory, writer, approvals=grants,
                               clock=lambda: clock[0], scoped_credentials_verified=True)
    assert writer.memory.list_objects() == []
