"""Single-result pilot tests with no live SQL or R2 writer."""
import base64
from datetime import timedelta
from hashlib import sha256
import json
from types import SimpleNamespace
from uuid import uuid4

from botocore.exceptions import ClientError
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.jobs import v47_final_pilot as pilot
from app.jobs.european_league_r2 import build_day, publish_day, source_for
from app.jobs.es_en_season_r2 import parse_season
from app.models import ActiveMatch, MatchResult
from app.storage.r2 import InMemoryObjectStore, parquet_rows
from test_v46_daily_results import engine

BEFORE = pilot.KICKOFF - timedelta(hours=1)
AFTER = pilot.KICKOFF + timedelta(hours=2)


@pytest.fixture
def source(monkeypatch):
    store = InMemoryObjectStore()
    store.bucket = pilot.BUCKET
    snapshot = {"inputs": {"fixture": {"id": str(pilot.MATCH_ID), "source_match_id": pilot.PROVIDER_ID,
        "league_id": pilot.LEAGUE, "season": pilot.SEASON, "date": str(pilot.DAY), "home_team": pilot.TEAMS[0],
        "away_team": pilot.TEAMS[1], "status": "SCHEDULED", "score": None, "kickoff_time": pilot.KICKOFF.isoformat()}}}
    body = json.dumps(snapshot).encode()
    checksum = sha256(body).hexdigest()
    monkeypatch.setattr(pilot, "SNAPSHOT_SHA", checksum)
    store.put_object(pilot.SNAPSHOT_KEY, body, content_type="application/json", metadata={"sha256": checksum})
    store._last_modified[pilot.SNAPSHOT_KEY] = BEFORE - timedelta(minutes=20)
    return store


def peer(store, score, *, swapped=False, finished=True, kickoff=pilot.KICKOFF, bad_hash=False):
    pin = source_for(pilot.LEAGUE, pilot.SEASON)
    home, away = pilot.TEAMS[::-1] if swapped else pilot.TEAMS
    raw = {"date": str(pilot.DAY), "round": "Matchday 12", "team1": home, "team2": away,
           "score": {"ft": score}, "matchIsFinished": finished}
    if kickoff is not None:
        raw["utcDate"] = kickoff.isoformat()
    store.pinned_fixture_bytes = json.dumps({"matches": [raw]}).encode("utf-8")
    rows = parse_season(pin, store.pinned_fixture_bytes)
    checksum = "b" * 64 if bad_hash else sha256(store.pinned_fixture_bytes).hexdigest()
    publish_day(store, *build_day(pin, checksum, pilot.DAY, rows))
    for item in store.list_objects("season-bulk/"):
        store._last_modified[item.key] = AFTER - timedelta(minutes=1)


def run(engine, source, output, *, when=AFTER, status="FINISHED", score=(1, 0), explicit=None):
    fixture = {"provider": "openligadb", "provider_match_id": pilot.PROVIDER_ID, "league_id": pilot.LEAGUE,
               "season": pilot.SEASON, "match_date": pilot.DAY, "start_time": pilot.KICKOFF, "status": status,
               "home_team": pilot.TEAMS[0], "away_team": pilot.TEAMS[1], "home_source_id": 91, "away_source_id": 134,
               "licence": "ODbL-1.0", "score": score, "source_observed_at": when, "source_sha256": "a" * 64,
               "source_explicit_finished": (status == "FINISHED") if explicit is None else explicit}
    return pilot.run(engine, source, output=output, provider=SimpleNamespace(get_match=lambda _: fixture),
        settings=Settings(_env_file=None, bundesliga_ingest_enabled=True), clock=lambda: when,
        fetch_independent=lambda _: source.pinned_fixture_bytes)


def test_scheduled_no_final_even_with_foreign_score_and_uuid_survives(engine, source):
    peer(source, [1, 0])
    output = InMemoryObjectStore()
    first = run(engine, source, output, when=BEFORE, status="SCHEDULED", score=None)
    assert first["status"] == "FINAL_PENDING" and first["objects"] == []
    assert first["prematch_snapshot"]["status"] == "VERIFIED"
    with Session(engine) as session:
        match, = session.scalars(select(ActiveMatch)).all()
        assert match.id == pilot.MATCH_ID and session.scalar(select(MatchResult)) is None
    final = run(engine, source, output)
    assert final["match_id"] == first["match_id"] and final["final_status"] == "RESULT_VERIFIED"
    with Session(engine) as session:
        result, = session.scalars(select(MatchResult)).all()
        proof = result.verification_receipt
        assert result.verified_at is not None
        assert proof["sources"][1]["source_sha256"] == sha256(source.pinned_fixture_bytes).hexdigest()
        assert proof["independent_explicit_final"]["finished"] is True
        assert proof["primary_explicit_finished"] is True


@pytest.mark.parametrize(("kind", "expected"), [
    ("missing", "FINAL_NOT_INDEPENDENTLY_VERIFIED"),
    ("swapped", "FINAL_NOT_INDEPENDENTLY_VERIFIED"),
    ("conflict", "FINAL_SCORE_CONFLICT"),
    ("checksum", "PREMATCH_SNAPSHOT_UNVERIFIED"),
])
def test_fails_closed_before_creating_any_proposal(engine, source, kind, expected):
    if kind != "missing":
        peer(source, [0, 1] if kind == "conflict" else [1, 0], swapped=kind == "swapped")
    if kind == "checksum":
        source.put_object(pilot.SNAPSHOT_KEY, b"bad", content_type="application/json")
    output = InMemoryObjectStore()
    report = run(engine, source, output)
    assert report["status"] == expected and report["objects"] == [] and output.list_objects() == []
    if kind != "checksum":
        with Session(engine) as session:
            match = session.scalar(select(MatchResult))
            assert match.status == "SOURCE_REPORTED" and match.verified_at is None


def test_two_exact_objects_receive_deterministic_receipts_and_conflicts_stop(engine, source):
    output = InMemoryObjectStore()
    peer(source, [1, 0])
    plan = run(engine, source, output)
    assert plan["status"] == "AWAITING_EXACT_WRITE_APPROVAL" and plan["planned_writes"] == 2
    assert plan["production_r2_put"] == "NOT_RUN"
    parquet, manifest = plan["objects"]
    assert manifest["requires_verified_readback_of"] == parquet["key"]
    assert all(obj["conditional_put"] == {"If-None-Match": "*", "metadata": {"sha256": obj["sha256"]}}
               and obj["readback_required"] and obj["separate_exact_approval_required"] for obj in plan["objects"])
    original = source.get_object(pilot.SNAPSHOT_KEY)
    assert json.loads(output.get_object(manifest["key"]))["parquet_key"] == parquet["key"]
    row, = parquet_rows(output.get_object(parquet["key"]))
    assert row["match_id"] == str(pilot.MATCH_ID) and row["home_score"] == 1 and row["away_score"] == 0
    assert all(sha256(output.get_object(obj["key"])).hexdigest() == obj["sha256"] for obj in plan["objects"])
    assert run(engine, source, output)["objects"] == plan["objects"]
    assert len(output.list_objects()) == 2 and source.get_object(pilot.SNAPSHOT_KEY) == original
    source.put_object(parquet["key"], b"unexpected", content_type="application/octet-stream")
    blocked = run(engine, source, output)
    assert blocked["status"] == "DESTINATION_CONFLICT" and blocked["planned_writes"] == 0


def test_scope_probe_uses_read_actions_for_one_exact_object(engine, source):
    peer(source, [1, 0])
    report = run(engine, source, InMemoryObjectStore())
    item = report["objects"][0]
    requests = []

    def rejected(method, status, code):
        def call(**params):
            requests.append((method, params))
            raise ClientError({"ResponseMetadata": {"HTTPStatusCode": status}, "Error": {"Code": code}}, method)
        return call

    def client(_, **kwargs):
        jwt = base64.b64decode(kwargs["aws_session_token"])[4:]
        assert kwargs["aws_secret_access_key"] == sha256(jwt).hexdigest()
        payload = json.loads(base64.urlsafe_b64decode(jwt.split(b".")[1] + b"==="))
        assert payload["actions"] == ["GetObject", "HeadObject"]
        assert payload["paths"] == {"objectPaths": [item["key"]]}
        assert payload["exp"] - payload["iat"] == 180
        return SimpleNamespace(head_object=rejected("Head", 403, "403"),
            list_objects_v2=rejected("List", 403, "AccessDenied"),
            get_object=rejected("Get", 404, "NoSuchKey"), close=lambda: requests.append(("closed", {})),
            meta=SimpleNamespace(events=SimpleNamespace(register=lambda *_: None)))

    kwargs = {"read_store": source, "endpoint": "https://" + "a" * 32 + ".r2.cloudflarestorage.com",
              "access_id": "fixture", "secret": "fixture-secret", "clock": lambda: AFTER, "client_factory": client}
    with pytest.raises(PermissionError):
        pilot.readonly_scope_probe(report, item["key"], "0" * 64, **kwargs)
    with pytest.raises(PermissionError):
        pilot.readonly_scope_probe({**report, "match_id": str(uuid4())}, item["key"], item["sha256"], **kwargs)
    assert requests == []
    result = pilot.readonly_scope_probe(report, item["key"], item["sha256"], **kwargs)
    assert result["status"] == "PASS" and requests[0][1]["Key"] == pilot.SNAPSHOT_KEY
    assert requests[2][1]["Key"] == item["key"]
    with pytest.raises(PermissionError):
        pilot.only_read(SimpleNamespace(name="PutObject"))


def test_interrupted_manifest_is_recovered_without_duplicate_parquet(engine, source, monkeypatch):
    peer(source, [1, 0])
    output = InMemoryObjectStore()
    put = output.put_object_if_absent

    def interrupted(key, *args, **kwargs):
        if key.endswith(".json"):
            raise OSError("fixture interruption")
        return put(key, *args, **kwargs)

    monkeypatch.setattr(output, "put_object_if_absent", interrupted)
    halted = run(engine, source, output)
    assert halted["status"] == "ARCHIVE_REHEARSAL_FAILED" and halted["objects"] == []
    orphan, = output.list_objects()
    with Session(engine) as session:
        assert session.scalar(select(MatchResult.verified_at)) is not None
    monkeypatch.setattr(output, "put_object_if_absent", put)
    resumed = run(engine, source, output)
    assert resumed["objects"][0]["key"] == orphan.key and len(output.list_objects()) == 2


def test_saved_scope_waits_for_final_without_prompting(tmp_path, monkeypatch):
    (tmp_path / "plan.json").write_text('{"status":"FINAL_NOT_INDEPENDENTLY_VERIFIED","objects":[]}')
    monkeypatch.setattr(pilot, "getpass", lambda _: pytest.fail("Unexpected credential request"))
    with pytest.raises(PermissionError):
        pilot._saved_scope_probe(tmp_path, "parquet", None, None)


@pytest.mark.parametrize(("options", "reason"), [
    ({"finished": False}, "INDEPENDENT_EXPLICIT_FINAL_OR_KICKOFF_MISSING"),
    ({"kickoff": None}, "INDEPENDENT_EXPLICIT_FINAL_OR_KICKOFF_MISSING"),
    ({"kickoff": pilot.KICKOFF + timedelta(minutes=15)}, "INDEPENDENT_EXPLICIT_FINAL_OR_KICKOFF_MISSING"),
    ({"bad_hash": True}, "INDEPENDENT_SOURCE_SHA256_MISMATCH"),
])
def test_archive_score_is_not_a_substitute_for_explicit_source_final(engine, source, options, reason):
    peer(source, [1, 0], **options)
    output = InMemoryObjectStore()
    report = run(engine, source, output)
    assert report["status"] == "FINAL_NOT_INDEPENDENTLY_VERIFIED"
    assert report["independent_final_reason"] == reason and not output.list_objects()
    with Session(engine) as session:
        result, = session.scalars(select(MatchResult)).all()
        assert result.status == "SOURCE_REPORTED" and result.verified_at is None


def test_passed_kickoff_and_live_observation_remain_pending(engine, source):
    peer(source, [1, 0])
    output = InMemoryObjectStore()
    report = run(engine, source, output, status="LIVE", score=None)
    assert report["status"] == "FINAL_PENDING" and not output.list_objects()
    with Session(engine) as session:
        assert session.scalar(select(MatchResult)) is None


@pytest.mark.parametrize("occupied", [True, False])
def test_database_uuid_conflict_leaves_original_row_unmodified(engine, source, occupied):
    initial = pilot.MATCH_ID if occupied else uuid4()
    native = "99999" if occupied else pilot.PROVIDER_ID
    with Session(engine) as session:
        session.add(ActiveMatch(id=initial, provider="openligadb", provider_match_id=native, league_id=pilot.LEAGUE,
                                season=pilot.SEASON, home_team=pilot.TEAMS[0], away_team=pilot.TEAMS[1],
                                start_time=pilot.KICKOFF, status="SCHEDULED", expires_at=AFTER))
        session.commit()
    report = run(engine, source, InMemoryObjectStore())
    assert report["status"] == "STABLE_UUID_CONFLICT" and "ingest" not in report
    with Session(engine) as session:
        stored, = session.scalars(select(ActiveMatch)).all()
        assert (stored.id, stored.provider_match_id, stored.status) == (initial, native, "SCHEDULED")
