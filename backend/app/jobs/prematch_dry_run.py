"""The existing daily prediction worker's bounded, in-memory prematch dry-run."""
from collections import Counter, defaultdict
from datetime import date, datetime
from time import monotonic

from botocore.exceptions import BotoCoreError, ClientError

from app.analysis import prematch_evidence as evidence
from app.analysis.archive_readback import history_seasons, read_prediction_history
from app.analysis.r2_match_analysis import ISTANBUL, cutoff_at
from app.api.daily_fixtures import approved_catalog, collect_fixtures
from app.api.r2_daily_bulletin import _season, read_day
from app.jobs.daily_analysis_worker import ArchiveReads, MAX_MATCHES, MAX_READS
from app.jobs.european_league_r2 import BUCKET, LEAGUES, SEASONS
from app.storage.r2 import InMemoryObjectStore, R2ObjectStore

PREMATCH_LEAGUES = ("de.bl1", "en.pl", "fr.1", "es.1", "it.1", "be.1", "tr.1")
READ_ERRORS = (ValueError, TypeError, KeyError, RuntimeError, OSError, BotoCoreError, ClientError)


def archived_calibration(reads, league, season, cutoff):
    today = cutoff.astimezone(ISTANBUL).date()
    completed, partitions = [], {}

    def verified_result(target):
        archive_day = date.fromisoformat(target["date"])
        key = (target["season"], archive_day)
        if key not in partitions:
            partitions[key] = {row["id"]: row for row in read_day(
                reads, league, key[0], archive_day, with_receipt=True)}
        return partitions[key].get(target["id"])

    for scope in history_seasons(league, season):
        prefix = evidence.scope_prefix(evidence.SETTLEMENT, league, scope)
        for item in reads.list_objects_bounded(prefix, 1000):
            item_day = item.key.removeprefix(prefix).partition("/")[0].removeprefix("date=")
            if date.fromisoformat(item_day) >= today:
                continue
            if item.last_modified is None:
                raise ValueError("PREMATCH_SETTLEMENT_STORAGE_TIME_INVALID")
            if item.last_modified < cutoff:
                completed.append(evidence.read_settlement(reads, item.key, cutoff, verified_result=verified_result))
    return evidence.calibration_report(league, completed, cutoff)


def settle_day(reads, output, fixtures, day, season, clock, metrics, skipped, cap, evidence_filter=None):
    final = {row["id"]: row for row in fixtures if row["status"] == "FINISHED" and row["score"] is not None}
    receipts = []
    archive_days = {}
    final_leagues = {fixture["league_id"] for fixture in final.values()}
    for league in (league for league in PREMATCH_LEAGUES if league in final_leagues):
        prefix = evidence.scope_prefix(evidence.EVIDENCE, league, season, day.isoformat())
        if evidence_filter and not evidence_filter[0].startswith(prefix):
            continue
        keys = [evidence_filter] if evidence_filter else [(item.key, None)
                for item in reads.list_objects_bounded(prefix, 100)]
        for object_key, expected_sha in keys:
            if len(receipts) == cap:
                return receipts
            try:
                captured, receipt = evidence.read_snapshot(reads, object_key, clock(), expected_sha=expected_sha)
                target = captured["inputs"]["fixture"]
                current = final.get(target["id"])
                if not current or not target["archive_day"]:
                    skipped["FINAL_EVIDENCE_UNAVAILABLE"] += 1
                    continue
                archive_day = date.fromisoformat(target["archive_day"])
                key = (league, archive_day)
                if key not in archive_days:
                    archive_days[key] = {row["id"]: row for row in read_day(
                        reads, league, season, archive_day, with_receipt=True)}
                archive_row = archive_days[key].get(target["id"])
                if archive_row is None:
                    skipped["FINAL_EVIDENCE_UNAVAILABLE"] += 1
                    continue
                settlement = evidence.make_settlement(receipt, current, archive_row)
                saved, new = evidence.save_settlement(output, settlement, captured, clock=clock)
                receipts.append(saved)
                metrics["settlements_created" if new else "settlements_reused"] += 1
            except READ_ERRORS:
                skipped["FINAL_EVIDENCE_UNVERIFIED"] += 1
    return receipts


def run(day, source, *, league="all", output=None, max_matches=MAX_MATCHES, max_reads=1000,
        max_groq_calls=0, settle=False, clock=None, fixture_loader=collect_fixtures, settlement_evidence=None,
        provider_match_id=None):
    from app.jobs.daily_prediction_worker import prediction_key, read_record

    clock = clock or (lambda: datetime.now(ISTANBUL))
    now = clock()
    today = now.astimezone(ISTANBUL).date()
    season = _season(day)
    if (league not in ("all", *LEAGUES) or season not in SEASONS or not -3 <= (day - today).days <= 7
            or (not settle and day < today) or (settle and day > today)
            or not 1 <= max_matches <= MAX_MATCHES or not 1 <= max_reads <= MAX_READS or max_groq_calls != 0):
        raise ValueError("PREMATCH_DRY_RUN_SCOPE_INVALID")
    if provider_match_id is not None and (settle or league == "all" or not isinstance(provider_match_id, str)
                                          or not provider_match_id.isascii() or not provider_match_id.isdecimal()):
        raise ValueError("PREMATCH_DRY_RUN_FIXTURE_SCOPE_INVALID")
    if isinstance(source, R2ObjectStore) and source.bucket != BUCKET:
        raise ValueError("ARCHIVE_BUCKET_MISMATCH")
    output = InMemoryObjectStore() if output is None else output
    if type(output) is not InMemoryObjectStore:
        raise PermissionError("PREMATCH_DRY_RUN_REQUIRES_IN_MEMORY_OUTPUT")
    reads = ArchiveReads(source, limit=max_reads, deadline=monotonic() + 90)
    selected = None if league == "all" else {league}
    fixtures = fixture_loader(reads, day, now, leagues=selected, with_history_hints=not settle)
    metrics = Counter(dict.fromkeys(("fixtures", "verified_kickoffs", "snapshots_created", "snapshots_reused",
                                     "settlements_created", "settlements_reused", "calibrated_matches", "groq_calls"), 0))
    metrics.update(fixtures=len(fixtures["matches"]),
                   verified_kickoffs=sum(bool(row["kickoff_time"]) for row in fixtures["matches"]))
    skipped, failures, calibrations, samples, completed = Counter(), list(fixtures["failures"]), {}, [], []
    if settle:
        completed = settle_day(reads, output, fixtures["matches"], day, season, clock, metrics, skipped, max_matches,
                               evidence_filter=settlement_evidence)
    else:
        cutoff = min(cutoff_at(day), cutoff_at(today))
        groups = defaultdict(list)
        ids = Counter(row["id"] for row in fixtures["matches"])
        native = Counter((row["league_id"], row["source_match_id"]) for row in fixtures["matches"])
        for row in fixtures["matches"]:
            if provider_match_id is not None and (row["league_id"], row["source_match_id"]) != (league, provider_match_id):
                skipped["PILOT_FIXTURE_NOT_SELECTED"] += 1
                continue
            if not row["kickoff_time"]:
                skipped["KICKOFF_UNVERIFIED"] += 1
                continue
            try:
                evidence.fixture_identity(row)
                if ids[row["id"]] != 1 or native[row["league_id"], row["source_match_id"]] != 1:
                    skipped["PREMATCH_MATCH_ID_CONFLICT"] += 1
                    continue
                if not evidence.stamp(row["source_observed_at"]) <= clock() < evidence.stamp(row["kickoff_time"]):
                    skipped["PREMATCH_WINDOW_CLOSED"] += 1
                    continue
            except READ_ERRORS:
                skipped["FIXTURE_EVIDENCE_INVALID"] += 1
                continue
            groups[row["league_id"]].append(row)
        for league_id in (league for league in PREMATCH_LEAGUES if league in groups):
            matches = groups[league_id]
            remaining = max_matches - len(completed)
            if not remaining:
                skipped["MATCH_LIMIT"] += len(matches)
                continue
            try:
                calibration = archived_calibration(reads, league_id, season, cutoff)
            except READ_ERRORS:
                calibration = evidence.calibration_report(league_id, (), cutoff)
                failures.append({"league_id": league_id, "reason": "PREMATCH_HOLDOUT_UNAVAILABLE"})
            calibrations[league_id] = calibration
            try:
                index = read_prediction_history(reads, league_id, season, cutoff.date(), cached=False,
                                                catalog_loader=approved_catalog, with_receipts=True)
            except READ_ERRORS:
                failures.append({"league_id": league_id, "reason": "HISTORY_UNAVAILABLE"})
                skipped["HISTORY_UNAVAILABLE"] += len(matches)
                continue
            for row in sorted(matches, key=lambda row: (row["kickoff_time"], row["id"]))[:remaining]:
                try:
                    candidate = evidence.make_snapshot(row, index.rows, cutoff=cutoff, calibration=calibration, clock=clock)
                    key = evidence.evidence_key(candidate)
                    evidence.validate_snapshot(candidate, key, clock())
                    if reads.head_object(key):
                        snapshot, receipt = evidence.read_snapshot(reads, key, clock())
                        evidence.check_same_snapshot(snapshot, candidate)
                        evidence_store, new = reads, False
                    else:
                        snapshot, receipt, new = evidence.save_snapshot(output, candidate, clock=clock)
                        evidence_store = output
                    metrics["snapshots_created" if new else "snapshots_reused"] += 1
                    projection = evidence.projection(snapshot, receipt)
                    forecast_key = prediction_key(day, row["id"], projection["model_version"], projection["input_sha256"])
                    if clock() >= evidence.stamp(projection["kickoff"]):
                        raise ValueError("PREMATCH_WINDOW_CLOSED")
                    stored = reads.head_object(forecast_key) if evidence_store is reads else None
                    if stored:
                        read_record(reads, forecast_key, info=stored, now=clock())
                    else:
                        evidence.immutable_write(output, forecast_key, projection)
                        read_record(output, forecast_key, now=clock(), evidence_store=evidence_store)
                    forecast = projection["forecast"]
                    metrics["calibrated_matches"] += forecast["status"] == "CALIBRATED"
                    completed.append({**receipt, "match_id": row["id"], "input_sha256": snapshot["input_sha256"],
                                      "kickoff": row["kickoff_time"], "prediction_status": forecast["status"]})
                    if not samples:
                        samples.append(snapshot)
                except READ_ERRORS as error:
                    skipped[str(error) if isinstance(error, ValueError) and str(error).startswith("PREMATCH_")
                            else "PREMATCH_SNAPSHOT_REJECTED"] += 1
            skipped["MATCH_LIMIT"] += max(0, len(matches) - remaining)
    return {"status": "CHECKED", "mode": "SETTLEMENT_DRY_RUN" if settle else "PREMATCH_DRY_RUN",
            "day": day.isoformat(), "model": evidence.model.VERSION,
            "metrics": {**metrics, "r2_reads": reads.calls.total(), "r2_operations": dict(reads.calls)},
            "skipped": {key: count for key, count in skipped.items() if count}, "sources": failures,
            "blocked_leagues": fixtures["blocked_leagues"], "calibration": calibrations,
            "receipts": completed, "example": next(iter(samples), None)}
