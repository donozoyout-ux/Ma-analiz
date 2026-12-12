"""Run one explicitly selected V6 batch on an external worker."""
import argparse
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
import json
import os
from types import SimpleNamespace

import httpx
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy import create_engine, func, select, text, update
from sqlalchemy.exc import DBAPIError

from app.archive import v6_daily as archive
from app.db.v6_daily import fixture_batches, grades, matches, predictions, runs
from app.jobs.v6_store import (
    actuals, canonical, digest, performance, record_prediction, settle, upsert_observations, verify_openfootball,
)
from app.providers.v6_daily import ISTANBUL, Sources, SourceFailure
from app.providers import v6_openfootball
from app.storage.r2 import R2ObjectStore

LOCK = 60293006
JOBS = ("fixtures", "fixture-recheck", "active-matches", "prematch", "results", "archive", "performance", "retention-dry-run")
FAILURE_STATUSES = {
    "ACCESS_DENIED", "NETWORK_ERROR", "PAGINATION_LIMIT", "RATE_LIMITED", "RUN_QUOTA_EXHAUSTED",
    "SOURCE_HTTP_ERROR", "SOURCE_NOT_CONFIGURED", "SOURCE_NOT_FOUND", "SOURCE_SCHEMA_ERROR", "SOURCE_TIME_BUDGET",
}
RECENT_LIMIT = 400
ARCHIVE_DELAY = timedelta(hours=6)


def clock():
    return datetime.now(timezone.utc)


def bounds(day):
    return datetime.combine(day, time.min, ISTANBUL), datetime.combine(day + timedelta(days=1), time.min, ISTANBUL)


def collect(connection, sources, job, now):
    day = now.astimezone(ISTANBUL).date()
    first, last = (day - timedelta(days=2), day) if job == "results" else (day, day + timedelta(days=7))
    with connection.begin():
        last_actual = connection.scalar(select(func.max(runs.c.started_at)).where(
            runs.c.job.in_(("fixtures", "fixture-recheck", "results")),
            runs.c.status.not_in(("RUNNING", "DEFERRED")),
        ))
    if last_actual and now - last_actual < timedelta(minutes=15):
        return {"status": "DEFERRED", "reason": "SOURCE_COOLDOWN"}
    observations = sources.collect(first, last)
    observed = any(row["status"] in ("AVAILABLE", "NO_MATCHES") for row in sources.report)
    batch_id = None
    alternative_report, technical, observations_report, corroboration = [], {}, {}, {}
    if job == "results":
        candidates, alternative_report = v6_openfootball.collect(sources, first, last)
        with connection.begin():
            finals = (row for row in observations if row["status"] == "REPORTED_FINAL")
            observations_report = upsert_observations(connection, finals, now=now, allow_create=False)
            corroboration = verify_openfootball(connection, candidates, now=now)
        technical = finalize_matches(connection, sources, now)
    elif observed:
        with connection.begin():
            batch_id = connection.scalar(fixture_batches.insert().values(
                collected_at=now, last_day=last, observations=observations,
            ).returning(fixture_batches.c.id))
    partial = (
        any(row["status"] in FAILURE_STATUSES or row["status"] == "LICENSE_BLOCKED" and row["source"] == "bzzoiro"
            for row in sources.report)
        or technical.get("held", 0) > 0 or bool(technical.get("source_errors"))
        or any(observations_report.get(key) for key in (
            "QUARANTINED", "SCORE_CONFLICT", "IDENTITY_CONFLICT", "FIXTURE_NOT_REGISTERED",
        ))
        or bool(corroboration.get("SCORE_CONFLICT"))
        or any(row["status"] in FAILURE_STATUSES for row in alternative_report)
    )
    status = "FAILED" if not observed else (
        "PARTIAL" if partial else "SUCCESS"
    )
    return dict(status=status, first_day=first.isoformat(), last_day=last.isoformat(), coverage=sources.report,
                quota=sources.quota(), batch_id=batch_id, collected=len(observations),
                observations=observations_report, technical=technical,
                alternative_coverage=alternative_report, alternative_observations=corroboration)


def apply_fixture_batches(connection, now):
    """Commit each independent batch's match mutations and its acknowledgement together."""
    counts = Counter()
    today = now.astimezone(ISTANBUL).date()
    applied = deferred = 0
    for _ in range(16):
        with connection.begin():
            batch = connection.execute(select(fixture_batches).where(
                fixture_batches.c.applied_at.is_(None),
            ).order_by(fixture_batches.c.id).limit(1).with_for_update()).mappings().first()
            if batch is None:
                break
            if batch["last_day"] < today:
                deferred += 1
            else:
                counts.update(upsert_observations(connection, batch["observations"],
                                                  now=batch["collected_at"], verify=False))
                applied += 1
            connection.execute(update(fixture_batches).where(fixture_batches.c.id == batch["id"]).values(applied_at=now))
    status = "PARTIAL" if applied + deferred == 16 or counts["IDENTITY_CONFLICT"] or counts["SCORE_CONFLICT"] else "SUCCESS"
    return {"status": status, "batches_applied": applied, "batches_expired": deferred, "observations": dict(counts)}


def finalize_matches(connection, sources, now):
    errors = Counter()
    settled = seen = 0
    with connection.begin():
        rows = connection.execute(select(matches).where(
            matches.c.status.in_(("PENDING_FINAL", "VERIFIED_FINAL")),
            matches.c.sources["bzzoiro"]["status"].astext == "REPORTED_FINAL",
            matches.c.quarantine.is_(None), matches.c.archive.is_(None), matches.c.archive_pending.is_(False),
            matches.c.kickoff.between(now - timedelta(days=3), now),
            (matches.c.technical_checked_at.is_(None)
             | (matches.c.technical_checked_at <= now - timedelta(hours=2))),
        ).order_by(matches.c.technical_checked_at.asc().nulls_first(), matches.c.kickoff.desc())
          .limit(RECENT_LIMIT + 1)).mappings().all()
    for row in rows[:RECENT_LIMIT]:
        item = row["sources"]["bzzoiro"]
        statistics = dict(row["statistics"])
        checked = row["technical_checked_at"]
        try:
            technical = sources.technical(item)
            statistics.update({key: value for key, value in technical.items()
                               if statistics[key] is None and value is not None})
            checked = now
            seen += 1
        except SourceFailure as exc:
            errors[str(exc)] += 1
        except (KeyError, TypeError, ValueError, AttributeError):
            errors["TECHNICAL_SCHEMA_ERROR"] += 1
        with connection.begin():
            connection.execute(update(matches).where(matches.c.id == row["id"]).values(
                statistics=statistics, technical_checked_at=checked))
            settled += settle(connection, {**row, "statistics": statistics})
    held = max(0, len(rows) - RECENT_LIMIT)
    return dict(enriched=seen, settled_markets=settled, source_errors=dict(errors + sources.technical_errors), held=held)


def prematch(connection, now, load_history=None, *, snapshot_repo=None):
    from app.analysis.local_hybrid import HybridState
    from app.analysis.local_europe import Europe
    from app.analysis.local_model_selection import tournament
    from app.archive.v6_production import load_archive, team_identity
    from app.archive.v6_snapshot import repository
    from app.archive.v6_snapshot_analysis import FixtureSnapshot

    cutoff = now.astimezone(ISTANBUL).date().isoformat()
    with connection.begin():
        fixtures = connection.execute(select(matches).where(
            matches.c.kickoff > now, matches.c.kickoff <= now + timedelta(hours=2),
            matches.c.status == "SCHEDULED", matches.c.quarantine.is_(None),
            ~select(predictions.c.match_id).where(predictions.c.match_id == matches.c.id).exists(),
        ).order_by(matches.c.kickoff).limit(RECENT_LIMIT)).mappings().all()
    if not fixtures:
        return {"recorded": 0, "eligible_fixtures": 0}
    if snapshot_repo is None and load_history is None and (
        os.getenv("V6_ANALYSIS_SNAPSHOT_SHA256") or os.getenv("V6_ANALYSIS_SNAPSHOT_CHANNEL")
    ):
        snapshot_repo = repository()

    if snapshot_repo is not None:
        day = date.fromisoformat(cutoff)
        snapshot_repo.day(day)
        model_hash = snapshot_repo.open()["data_sha256"]

        def predict(fixture):
            view = FixtureSnapshot(snapshot_repo, day, {"competition": fixture["league"],
                                   "teams": [{"team": fixture[side]} for side in ("home", "away")]})
            return view.keys, view.experimental()

        version = "v6-hybrid-snapshot-1"
    else:
        # Explicit offline fallback. Web processes never use this path.
        history, _ = (load_history or load_archive)()
        history = [row for row in history if row["date"] < cutoff]
        dataset_hash = sha256()
        for row in history:
            dataset_hash.update(canonical(row) + b"\n")
        model_hash = dataset_hash.hexdigest()
        state = HybridState(history, cutoff)
        report = tournament(history, cutoff)
        europe = Europe(history, cutoff)
        european_report = europe.calibrated()

        def predict(fixture):
            league = fixture["league"]
            keys = [(league, *team_identity(league, fixture[side])) for side in ("home", "away")]
            if not league.startswith("uefa."):
                return keys, state.predict(*keys, report, cutoff)
            cup = {"league": league, **{f"{side}_team": fixture[side] for side in ("home", "away")},
                   **{f"{side}_identity": json.dumps(keys[index][1:])
                      for index, side in enumerate(("home", "away"))}}
            clubs = [europe.resolve(cup, side) for side in ("home", "away")]
            domestic = [(club[0], "bzzoiro", club[1]) if club else None for club in clubs]
            return keys, europe.predict(*domestic, european_report)

        version = "v6-hybrid-experimental-1"
    recorded = insufficient = passed = 0
    for fixture in fixtures:
        keys, values = predict(fixture)
        output = {key: value["probabilities"] for key, value in values.items() if value["status"] == "EXPERIMENTAL"}
        if not output:
            insufficient += 1
            continue
        if clock() >= fixture["kickoff"]:
            passed += 1
            continue
        sufficiency = {key: {field: value.get(field) for field in ("status", "team_samples", "league_samples", "model")}
                       for key, value in values.items()}
        input_hash = digest([model_hash, fixture["id"], fixture["kickoff"].isoformat(), keys, fixture["sources"]])
        try:
            with connection.begin():
                recorded += record_prediction(connection, fixture, model=version, data_sha256=input_hash,
                                              cutoff=now.astimezone(ISTANBUL).date(), output=output,
                                              sufficiency=sufficiency)
        except DBAPIError as exc:
            if "V6_PREDICTION_KICKOFF_OR_STATUS" not in str(exc.orig):
                raise
            passed += 1
    return dict(recorded=recorded, eligible_fixtures=len(fixtures), insufficient=insufficient, kickoff_passed=passed)


def archive_matches(connection, store, now):
    with connection.begin():
        disputed = connection.execute(select(matches).where(
            matches.c.quarantine.is_not(None), matches.c.archive.is_not(None),
            matches.c.archive["quarantine_marker"].astext.is_(None),
        ).order_by(matches.c.kickoff).limit(RECENT_LIMIT + 1)).mappings().all()
        rows = connection.execute(select(matches).where(
            matches.c.verified_at.is_not(None), matches.c.quarantine.is_(None),
            matches.c.archive.is_(None), matches.c.kickoff <= now - ARCHIVE_DELAY,
        ).order_by(matches.c.kickoff).limit(RECENT_LIMIT + 1)).mappings().all()
    receipts = failures = 0
    errors = Counter()
    latest = None
    revoked = 0
    for row in disputed[:RECENT_LIMIT]:
        try:
            marker = archive.publish_quarantine(store, row)
        except (OSError, ValueError, KeyError, TypeError, BotoCoreError, ClientError) as exc:
            errors[type(exc).__name__] += 1
            failures += 1
            continue
        with connection.begin():
            connection.execute(update(matches).where(matches.c.id == row["id"]).values(
                archive={**row["archive"], "quarantine_marker": marker}))
        revoked += 1
    for row in rows[:RECENT_LIMIT]:
        with connection.begin():
            # Freeze the exact archive input across worker death and partial R2 writes.
            connection.execute(update(matches).where(matches.c.id == row["id"]).values(archive_pending=True))
            settle(connection, row)
        try:
            receipt = archive.publish(store, row, now=now)
        except (OSError, ValueError, KeyError, TypeError, BotoCoreError, ClientError) as exc:
            errors[type(exc).__name__] += 1
            failures += 1
            continue
        with connection.begin():
            connection.execute(update(matches).where(matches.c.id == row["id"]).values(
                archive=receipt, archive_pending=False))
        receipts += 1
        latest = max(latest or "", receipt["archived_at"])
    more = max(len(rows), len(disputed)) > RECENT_LIMIT
    return dict(status="PARTIAL" if failures or more else "SUCCESS", archived=receipts,
                quarantine_markers=revoked, failed=failures, source_errors=dict(errors),
                last_archived_at=latest, more_pending=more)


def retention_plan(connection, store, now):
    with connection.begin():
        candidates = connection.execute(select(matches).where(
            matches.c.kickoff <= now - timedelta(hours=32),
        ).order_by(matches.c.kickoff).limit(RECENT_LIMIT + 1)).mappings().all()
    reasons = Counter()
    ids = []
    for match in candidates[:RECENT_LIMIT]:
        if not match["verified_at"] or match["quarantine"]:
            reasons["FINAL_NOT_VERIFIED_OR_QUARANTINED"] += 1
            continue
        if now - match["verified_at"] < timedelta(hours=32):
            reasons["RETENTION_WINDOW_OPEN"] += 1
            continue
        if not match["archive"] or match["archive_pending"]:
            reasons["ARCHIVE_INCOMPLETE"] += 1
            continue
        with connection.begin():
            records = connection.execute(select(predictions).where(predictions.c.match_id == match["id"])).mappings().all()
            saved = {tuple(row) for row in connection.execute(select(grades.c.model, grades.c.market, grades.c.actual)
                                                            .where(grades.c.match_id == match["id"]))}
        expected = actuals(match)
        if any((record["model"], market, expected[market]) not in saved
               for record in records for market in record["output"].keys() & expected.keys()):
            reasons["PREDICTION_SETTLEMENT_NOT_PRESERVED"] += 1
            continue
        try:
            archive.check_payload(store, match["archive"]["manifest_key"], receipt=match["archive"],
                                  expected_row=archive.archive_row(match))
        except (OSError, ValueError, KeyError, TypeError, BotoCoreError, ClientError):
            reasons["ARCHIVE_READBACK_OR_HASH_FAILED"] += 1
            continue
        ids.append(match["id"])
    return dict(dry_run=True, deleted=0, retention_hours=32, eligible=ids, held=dict(reasons),
                truncated=len(candidates) > RECENT_LIMIT)


def run(engine, job, work, *, now=None):
    now = now or clock()
    with engine.connect() as connection:
        with connection.begin():
            acquired = connection.scalar(text("select pg_try_advisory_lock(:lock)"), {"lock": LOCK})
            if not acquired:
                return {"status": "LOCK_BUSY", "job": job}
            connection.execute(update(runs).where(runs.c.status == "RUNNING").values(
                finished_at=now, status="INTERRUPTED", report={"reason": "PREVIOUS_LOCK_RELEASED"}))
            run_id = connection.scalar(runs.insert().values(
                job=job, day=now.astimezone(ISTANBUL).date(), started_at=now, status="RUNNING",
            ).returning(runs.c.id))
        try:
            result = work(connection, now)
            status = result.pop("status", "SUCCESS")
        except Exception as exc:
            # Error types are safe in CI and diagnostics. DB URLs and provider tokens stay private.
            result = {"error_type": type(exc).__name__}
            status = "FAILED"
        finally:
            with connection.begin():
                connection.execute(update(runs).where(runs.c.id == run_id).values(
                    finished_at=clock(), status=status, report=result))
                connection.execute(text("select pg_advisory_unlock(:lock)"), {"lock": LOCK})
        return dict(job=job, status=status, run_id=run_id, **result)


def performance_check(connection, now):
    day = now.astimezone(ISTANBUL).date()
    _, end = bounds(day)
    first = bounds(day - timedelta(days=89))[0]
    with connection.begin():
        candidates = connection.execute(select(matches).where(
            matches.c.final.is_not(None), matches.c.quarantine.is_(None), matches.c.archive.is_(None),
            matches.c.kickoff >= first,
            select(predictions.c.match_id).where(predictions.c.match_id == matches.c.id).exists(),
        ).order_by(matches.c.kickoff.desc()).limit(RECENT_LIMIT + 1)).mappings().all()
        settled = sum(settle(connection, row) for row in candidates[:RECENT_LIMIT])
        windows = {str(days): performance(connection, bounds(day - timedelta(days=days - 1))[0], end)
                   for days in (7, 30, 90)}
    return {"status": "PARTIAL" if len(candidates) > RECENT_LIMIT else "SUCCESS",
            "through_day": day.isoformat(), "settled_markets": settled, "windows": windows}


def configured_store(*, write=False):
    if write and os.getenv("V6_DAILY_R2_WRITE") != "1":
        raise PermissionError("V6_DAILY_R2_WRITE_DISABLED")
    cfg = SimpleNamespace(
        r2_endpoint=os.environ["V6_DAILY_R2_ENDPOINT"], r2_access_key_id=os.environ["V6_DAILY_R2_ACCESS_KEY_ID"],
        r2_secret_access_key=os.environ["V6_DAILY_R2_SECRET_ACCESS_KEY"], r2_bucket=os.environ["V6_DAILY_R2_BUCKET"],
        r2_configured=True, r2_region="auto",
    )
    return R2ObjectStore(settings=cfg, client_config=Config(
        connect_timeout=5, read_timeout=12, retries={"total_max_attempts": 2},
    ))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", choices=JOBS)
    args = parser.parse_args()
    if any(os.getenv(key, "false").lower() != "false"
           for key in ("AUTO_RETENTION_DELETE_ENABLED", "OPERATIONAL_DELETE_ENABLED")):
        parser.error("V6 requires both retention deletion flags to be false")
    url = os.environ["V6_DAILY_DATABASE_URL"].replace("postgresql://", "postgresql+psycopg://", 1)
    from sqlalchemy.pool import NullPool
    engine = create_engine(url, poolclass=NullPool, hide_parameters=True, connect_args={
        "connect_timeout": 8, "options": "-c statement_timeout=15000 -c lock_timeout=5000",
    })

    def work(connection, now):
        if args.job == "active-matches":
            return apply_fixture_batches(connection, now)
        if args.job == "prematch":
            return prematch(connection, now)
        if args.job == "performance":
            return performance_check(connection, now)
        if args.job in ("archive", "retention-dry-run"):
            store = configured_store(write=args.job == "archive")
            try:
                return (archive_matches if args.job == "archive" else retention_plan)(connection, store, now)
            finally:
                store.client.close()
        with httpx.Client(timeout=httpx.Timeout(10, connect=4), headers={"User-Agent": "MacAnaliz-V6/1.0 (+https://github.com/donozoyout-ux/Ma-analiz)"},
                          follow_redirects=False) as client:
            sources = Sources(client, token=os.getenv("BZZOIRO_API_KEY"),
                              bzz_allowed=os.getenv("V6_DAILY_BZZOIRO_ALLOWED") == "1",
                              odds_allowed=os.getenv("V6_DAILY_ODDS_ALLOWED") == "1")
            return collect(connection, sources, args.job, now)

    try:
        result = run(engine, args.job, work)
        print(json.dumps(result, ensure_ascii=False))
        return int(result["status"] in ("FAILED", "PARTIAL"))
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
