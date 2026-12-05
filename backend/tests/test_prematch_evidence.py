"""Offline proof failures, archive replay and the existing public delivery path."""
from copy import deepcopy
from datetime import date, datetime, timedelta

import pytest

from app.analysis import daily_prediction as model, prematch_evidence as evidence
from app.analysis.archive_readback import HistoryIndex
from app.analysis.r2_match_analysis import ISTANBUL, cutoff_at
from app.api import daily_prediction as api
from app.api.r2_daily_bulletin import read_day
from app.jobs import prematch_dry_run
from app.jobs.daily_analysis_worker import ArchiveReads
from app.jobs.daily_prediction_worker import prediction_key, read_record
from app.jobs.european_league_r2 import source_for
from app.storage import r2
from test_daily_analysis_worker import put_day
from test_real_daily_fixtures import DAY, LEAGUE, SEASON, make_history, sample_fixture

NOW = datetime(2026, 12, 5, 10, tzinfo=ISTANBUL)
KICKOFF = NOW + timedelta(hours=4)


@pytest.fixture
def clock(monkeypatch):
    now = [NOW]

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return now[0].astimezone(tz) if tz else now[0]

    monkeypatch.setattr(r2, "datetime", Frozen)
    return now


def timed(kickoff=KICKOFF, native="35"):
    row = sample_fixture(kickoff.isoformat())
    return {**row, "id": f"openligadb:{native}", "source_match_id": native,
            "date": kickoff.astimezone(ISTANBUL).date().isoformat(),
            "source_url": evidence.TIMED_SOURCE, "licence": evidence.LICENCE, "licence_url": evidence.LICENCE_URL,
            "source_sha256": "b" * 64, "source_revision": "b" * 64,
            "source_observed_at": (NOW - timedelta(minutes=1)).isoformat()}


def history():
    pin = source_for(LEAGUE, SEASON)
    rows = []
    for row in make_history():
        stamp = row["observed_at"]
        rows.append({**row, "league": LEAGUE, "season": SEASON, "source_url": pin.url, "history_proof": {
            "revision": pin.revision, "objects": [[f"season-bulk/openfootball/season={SEASON}/league={LEAGUE}/test",
                                                   "a" * 64]], "observed_at": stamp.isoformat(),
        }})
    return rows


def captured_report(cutoff, *, passes=False):
    report = evidence.calibration_report(LEAGUE, (), cutoff)
    if passes:
        report.update(training_start="2026-07-01", training_end="2026-08-01", holdout_start="2026-08-02",
                      holdout_end="2026-10-01", eligible_snapshots=200, evaluated=80,
                      available_at="2026-11-15T00:00:00+03:00",
                      sample_receipts=[evidence.fingerprint({"i": i}) for i in range(80)],
                      markets={"BTTS": {"passed": True, "n": 80, "outcomes": {"YES": 42, "NO": 38},
                                        "calibration_error": .05, "brier": .3, "baseline_brier": .4,
                                        "log_loss": .5, "baseline_log_loss": .6}})
    return report


def capture(row, clock, *, passes=False, rows=None):
    cutoff = cutoff_at(DAY)
    return evidence.make_snapshot(row, history() if rows is None else rows, cutoff=cutoff,
                                  calibration=captured_report(cutoff, passes=passes), clock=lambda: clock[0])


def install_prediction(store, row, clock, *, passes=True):
    snapshot, receipt, _ = evidence.save_snapshot(store, capture(row, clock, passes=passes), clock=lambda: clock[0])
    projection = evidence.projection(snapshot, receipt)
    key = prediction_key(row["date"], row["id"], model.VERSION, projection["input_sha256"])
    evidence.immutable_write(store, key, projection)
    return key, projection


def test_snapshot_readback_reuses_first_timestamp_and_rejects_modified_content(clock):
    store = r2.InMemoryObjectStore()
    row = timed()
    snapshot, receipt, created = evidence.save_snapshot(store, capture(row, clock), clock=lambda: clock[0])
    assert created
    assert evidence.read_snapshot(store, receipt["key"], clock[0], expected_sha=receipt["sha256"])[0] == snapshot
    assert len(snapshot["samples"]["home"]["windows"]["20"]) == 20
    assert all(game["id"] != "later" for game in snapshot["inputs"]["training"])
    clock[0] += timedelta(minutes=2)
    repeat = evidence.save_snapshot(store, capture(row, clock), clock=lambda: clock[0])
    assert repeat == (snapshot, receipt, False)
    assert len(store.list_objects()) == 1
    contradictory = deepcopy(snapshot)
    contradictory["statistics"][0]["team"] = "Different"
    with pytest.raises(ValueError, match="DERIVED_EVIDENCE_INVALID"):
        evidence.save_snapshot(store, contradictory, clock=lambda: clock[0])
    stored_bytes = store.get_object(receipt["key"])
    store.put_object(receipt["key"], stored_bytes + b" ", content_type="application/json",
                     metadata={"sha256": receipt["sha256"]})
    with pytest.raises(ValueError, match="READBACK_INVALID"):
        evidence.read_snapshot(store, receipt["key"], clock[0])


def test_source_revision_and_identity_select_distinct_append_only_keys(clock):
    store = r2.InMemoryObjectStore()
    regular = timed()
    revised = {**regular, "source_sha256": "c" * 64, "source_revision": "c" * 64}
    records = [evidence.save_snapshot(store, capture(row, clock), clock=lambda: clock[0])
               for row in (regular, revised, timed(native="36"))]
    assert len({receipt["key"] for _, receipt, created in records if created}) == 3
    assert len(store.list_objects()) == 3


@pytest.mark.parametrize(("update", "message"), [
    ({"league_id": "tr.1"}, "SOURCE_BLOCKED"),
    ({"licence": "UNKNOWN"}, "SOURCE_NOT_APPROVED"),
    ({"source_revision": "c" * 64}, "PAYLOAD_UNVERIFIED"),
    ({"id": "openligadb:99"}, "MATCH_ID_INVALID"),
    ({"kickoff_time": None}, "TIME_UNVERIFIED"),
    ({"kickoff_time": "2026-12-05T20:00:00"}, "TIME_UNVERIFIED"),
    ({"status": "FINISHED", "score": [1, 0]}, "STATUS_INVALID"),
])
def test_fixture_proof_is_fail_closed(clock, update, message):
    with pytest.raises(ValueError, match=message):
        capture({**timed(), **update}, clock)


def test_rejects_capture_or_storage_at_kickoff(clock):
    store = r2.InMemoryObjectStore()
    record = capture(timed(), clock)
    key = evidence.evidence_key(record)
    clock[0] = KICKOFF
    with pytest.raises(ValueError, match="TIME_OR_IDENTITY_INVALID"):
        evidence.save_snapshot(store, capture(timed(), clock), clock=lambda: clock[0])
    assert not store.list_objects()
    evidence.immutable_write(store, key, record)
    with pytest.raises(ValueError, match="STORAGE_TIME_UNVERIFIED"):
        evidence.read_snapshot(store, key, clock[0])


def test_rejects_historical_input_observed_after_the_cutoff_even_with_a_valid_hash(clock):
    record = capture(timed(), clock)
    row = record["inputs"]["training"][0]
    row["observed_at"] = NOW.isoformat()
    receipt = {**record["inputs"]["history_receipts"].pop(row["receipt"]), "observed_at": NOW.isoformat()}
    row["receipt"] = evidence.fingerprint(receipt)
    record["inputs"]["history_receipts"][row["receipt"]] = receipt
    record["input_sha256"] = evidence.fingerprint(record["inputs"])
    with pytest.raises(ValueError, match="PREMATCH_TRAINING_SCOPE_INVALID"):
        evidence.validate_snapshot(record, evidence.evidence_key(record), clock[0])


def test_requires_archive_final_and_independent_matching_provider_score(clock):
    store = r2.InMemoryObjectStore()
    pin = source_for(LEAGUE, SEASON)
    raw, _ = put_day(store, pin, DAY, [("A", "B", [2, 1])])
    canonical = raw[0]
    fixture = {**timed(), "id": canonical["id"], "archive_day": DAY.isoformat(),
               "identity_source": {"revision": pin.revision, "url": pin.url, "licence": pin.licence,
                                   "sha256": "d" * 64, "native_id": canonical["source_match_id"]}}
    snapshot, receipt, _ = evidence.save_snapshot(store, capture(fixture, clock), clock=lambda: clock[0])
    clock[0] = KICKOFF + timedelta(hours=2)
    for item in store.list_objects():
        if "/daily/" in item.key:
            store._last_modified[item.key] = clock[0]
    archive_row, = read_day(ArchiveReads(store, 12), LEAGUE, SEASON, DAY, with_receipt=True)
    final = {**fixture, "status": "FINISHED", "score": [2, 1], "source_observed_at": clock[0].isoformat()}
    record = evidence.make_settlement(receipt, final, archive_row)
    output = r2.InMemoryObjectStore()
    saved, created = evidence.save_settlement(output, record, snapshot, clock=lambda: clock[0])
    assert created
    assert evidence.save_settlement(output, record, snapshot, clock=lambda: clock[0]) == (saved, False)
    evidence.immutable_write(store, saved["key"], record)
    assert evidence.read_settlement(store, saved["key"], clock[0], verified_result=lambda _: archive_row)[2] == record
    with pytest.raises(ValueError, match="ARCHIVE_CHANGED"):
        evidence.read_settlement(store, saved["key"], clock[0], verified_result=lambda _: None)
    wrong = evidence.make_settlement(receipt, {**final, "score": [1, 1]}, archive_row)
    with pytest.raises(ValueError, match="SETTLEMENT_UNVERIFIED"):
        evidence.save_settlement(output, wrong, snapshot, clock=lambda: clock[0])


@pytest.mark.parametrize(("field", "value"), [
    ("calibration_error", .081), ("brier", .41), ("log_loss", .61), ("outcomes", {"YES": 69, "NO": 11}),
])
def test_no_market_can_claim_pass_below_existing_gates(field, value):
    cutoff = cutoff_at(DAY)
    report = captured_report(cutoff, passes=True)
    report["markets"]["BTTS"][field] = value
    with pytest.raises(ValueError, match="CALIBRATION_GATE_MISMATCH"):
        evidence.approved_calibration(report, LEAGUE, cutoff)


def test_holdout_replays_captured_rows_excluding_all_training_dates_in_holdout(monkeypatch):
    rows = history()
    holdout_items = []
    for offset in range(10, 0, -1):
        kickoff = KICKOFF - timedelta(days=offset)
        fixture = {**timed(kickoff, native=str(offset)),
                   "source_observed_at": (kickoff - timedelta(hours=2)).isoformat()}
        cutoff = cutoff_at(kickoff.date())
        capture_body = evidence.make_snapshot(fixture, rows, cutoff=cutoff, calibration=captured_report(cutoff),
                                              clock=lambda: kickoff - timedelta(hours=1))
        receipt = {"key": str(offset), "archived_at": (kickoff - timedelta(minutes=10)).isoformat()}
        final = {"fixture": {"score": [2, 1]}}
        stamp = (kickoff + timedelta(hours=2)).isoformat()
        settlement = {"sha256": evidence.fingerprint({"i": offset}), "archived_at": stamp}
        holdout_items.append((capture_body, receipt, final, settlement))

    fit = model.fit
    split = (KICKOFF - timedelta(days=4)).date().isoformat()
    observed = []

    def check(train, fixture):
        observed.append(fixture["date"])
        assert all(row["date"] < split for row in train)
        return fit(train, fixture)

    monkeypatch.setattr(model, "fit", check)
    report = evidence.calibration_report(LEAGUE, holdout_items, cutoff_at(DAY))
    assert report["holdout_start"] == split
    assert report["eligible_snapshots"] == 10 and observed
    assert report["evaluated"] < model.MIN_HOLDOUT
    assert not any(scores["passed"] for scores in report["markets"].values())


def test_worker_batches_history_and_reuses_snapshot_without_writes_to_source(clock, monkeypatch):
    source = r2.InMemoryObjectStore()
    output = r2.InMemoryObjectStore()
    matches = [timed(), timed(native="36"), {**timed(native="37"), "kickoff_time": None}]
    loads = []
    monkeypatch.setattr(prematch_dry_run, "read_prediction_history",
                        lambda *_args, **_kwargs: (loads.append(True) or HistoryIndex(history(), [], True)))
    args = {"output": output, "clock": lambda: clock[0],
            "fixture_loader": lambda *_a, **_kw: {"matches": matches, "failures": [], "blocked_leagues": []}}
    first = prematch_dry_run.run(DAY, source, **args)
    assert first["metrics"]["snapshots_created"] == 2 and first["skipped"] == {"KICKOFF_UNVERIFIED": 1}
    assert first["metrics"]["groq_calls"] == first["metrics"]["calibrated_matches"] == 0
    assert len(loads) == 1 and not source.list_objects()
    repeated = prematch_dry_run.run(DAY, source, **args)
    assert repeated["metrics"]["snapshots_created"] == 0 and repeated["metrics"]["snapshots_reused"] == 2
    assert len(output.list_objects()) == 4


@pytest.mark.parametrize("target, duplicate, count", [("36", False, 1), ("99", False, 0), ("36", True, 0)])
def test_worker_selects_only_exact_unique_provider_fixture(clock, monkeypatch, target, duplicate, count):
    matches = [timed(), timed(native="36")]
    if duplicate:
        matches.append({**matches[-1], "id": "conflicting-stable-id"})
    monkeypatch.setattr(prematch_dry_run, "read_prediction_history",
                        lambda *_a, **_kw: HistoryIndex(history(), [], True))
    output = r2.InMemoryObjectStore()
    result = prematch_dry_run.run(
        DAY, r2.InMemoryObjectStore(), league=LEAGUE, output=output, clock=lambda: clock[0],
        provider_match_id=target,
        fixture_loader=lambda *_a, **_kw: {"matches": matches, "failures": [], "blocked_leagues": []},
    )
    assert result["metrics"]["snapshots_created"] == count
    if count:
        obj, = output.list_objects_bounded(evidence.EVIDENCE, 1)
        snapshot, _ = evidence.read_snapshot(output, obj.key, clock[0])
        assert snapshot["inputs"]["fixture"]["source_match_id"] == target


def test_genuine_receipt_gate_feeds_preview_and_rejects_tampered_forecast(clock):
    store = r2.InMemoryObjectStore()
    row = timed()
    key, projection = install_prediction(store, row, clock)
    forecast, _ = read_record(store, key, now=clock[0])
    assert forecast["forecast"]["status"] == "CALIBRATED"
    assert set(forecast["forecast"]["probabilities"]) == {"BTTS"}
    report = {"matches": [row], "failures": [], "blocked_leagues": [], "day": DAY.isoformat(), "season": SEASON}
    result = api.build_prediction_bulletin(store, ArchiveReads(store, 25), report, DAY, clock[0],
                                           load_publications=lambda: {}, clock=lambda: clock[0])
    card, = result["matches"]
    assert card["display_status"] == "CALIBRATED_PREVIEW" and card["publication_status"] == "UNPUBLISHED"
    assert set(card["markets"]) == {"BTTS"}
    projection["forecast"]["probabilities"]["BTTS"] = {"YES": .99, "NO": .01}
    forged = evidence.canonical(projection)
    store.put_object(key, forged, content_type="application/json", metadata={"sha256": evidence.digest(forged)})
    with pytest.raises(ValueError, match="PREDICTION_READBACK_INVALID"):
        read_record(store, key, now=clock[0])


def test_persistent_writer_needs_exact_approval_and_worker_rejects_it(clock):
    from app.jobs.european_league_r2 import BUCKET

    local = r2.InMemoryObjectStore()

    class SimulatedR2(r2.R2ObjectStore):
        bucket = BUCKET

        def __init__(self):
            pass

        head_object = staticmethod(local.head_object)
        get_object_bounded = staticmethod(local.get_object_bounded)
        get_object_with_info = staticmethod(lambda key, cap: (local.get_object_bounded(key, cap), local.head_object(key)))
        put_object_if_absent = staticmethod(local.put_object_if_absent)

    target = SimulatedR2()
    record = capture(timed(), clock)
    key = evidence.evidence_key(record)
    with pytest.raises(PermissionError, match="ARCHIVE_WRITE_NOT_APPROVED"):
        evidence.save_snapshot(target, record, clock=lambda: clock[0], approved_write="c" * 64)
    assert not local.list_objects()
    approval = evidence.fingerprint({"key": key, "sha256": evidence.fingerprint(record)})
    assert evidence.save_snapshot(target, record, clock=lambda: clock[0], approved_write=approval)[2]
    assert len(local.list_objects()) == 1
    with pytest.raises(PermissionError, match="DRY_RUN_REQUIRES_IN_MEMORY"):
        prematch_dry_run.run(DAY, r2.InMemoryObjectStore(), output=target, clock=lambda: clock[0])


def test_dry_run_recovers_missing_projection_from_verified_archived_evidence(clock, monkeypatch):
    row = timed()
    source, output = r2.InMemoryObjectStore(), r2.InMemoryObjectStore()
    evidence.save_snapshot(source, capture(row, clock), clock=lambda: clock[0])
    monkeypatch.setattr(prematch_dry_run, "read_prediction_history",
                        lambda *_args, **_kwargs: HistoryIndex(history(), [], True))
    report = prematch_dry_run.run(DAY, source, output=output, clock=lambda: clock[0],
        fixture_loader=lambda *_args, **_kwargs: {"matches": [row], "failures": [], "blocked_leagues": []})
    assert report["metrics"]["snapshots_reused"] == 1
    assert not report["skipped"]
    assert len(source.list_objects()) == 1
    projection, = output.list_objects()
    assert read_record(output, projection.key, now=clock[0], evidence_store=source)[0]["match_id"] == row["id"]
