"""Serial V6 operations for an external runner. The default command is read-only."""
import argparse
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from functools import partial
import json
from os import getenv
import re
from time import monotonic

from botocore.config import Config
from sqlalchemy import create_engine, func, select, text, update
from sqlalchemy.orm import Session

from app.api.daily_fixtures import ISTANBUL, approved_catalog, collect_fixtures, fixture_pair
from app.api.source_bulletin import SOURCES, build_bulletin
from app.api.v6_preview import Archive
from app.archive.v6_cc0 import APPROVED_MANIFEST_SHA256
from app.archive.v6_daily_records import (
    METRICS, ROOT, archive_final, capture_prediction, digest, performance,
    put_checked, read_checked, read_final, settle_prediction, validate_prediction,
)
from app.core.config import get_settings
from app.jobs.daily_analysis_worker import ArchiveReads
from app.jobs.european_league_r2 import BUCKET, source_for
from app.jobs.ingestion import upsert_matches
from app.jobs.v511_inventory import pair
from app.jobs.v6_prediction_ledger import canonical, key_for
from app.models import ActiveMatch, JobRun, MatchResult
from app.providers.normalize import normalize_matches
from app.providers.openligadb import LICENCE, LICENCE_URL, OpenLigaDBProvider
from app.providers.result_sources import utc
from app.storage.r2 import R2ObjectStore

PHASES = ("collect", "tick", "report")
LOCK_ID = 600000000019
WINDOW_HOURS = 32
JOB_PREFIX = "v6_daily_"
MAX_MATCHES = 150
SOURCE_READS = 180
PROVIDER_BUDGET = {"openligadb": 4, "openfootball": 6, "r2": SOURCE_READS}


def clock():
    return datetime.now(timezone.utc)


def source_url(league):
    shortcut = next(s for s, lg, _ in SOURCES if lg == league)
    return f"https://api.openligadb.de/getmatchdata/{shortcut}/2026"


def timed_match(row, season, seen):
    start = utc(row["start_time"])
    observed = utc(row["source_observed_at"])
    league = row["league_id"]
    if start is None or observed is None or not str(row["provider_match_id"]).isdecimal():
        raise ValueError("UNPROVEN_TIMED_FIXTURE")
    return {"id": f"openligadb:{row['provider_match_id']}", "native": row["provider_match_id"], "date": start.astimezone(ISTANBUL).date().isoformat(),
            "league": league, "league_name": row["league_name"], "season": season,
            "home_team": row["home_team"], "away_team": row["away_team"], "kickoff": start.isoformat(),
            "observed_at": observed.isoformat(), "status": row["status"], "score": row.get("score"),
            "half_time": row.get("half_time_score"), "licence": seen["licence"], "source_url": source_url(league)}


def collect(store, day, now, *, bulletin_loader=None, domestic_loader=collect_fixtures):
    if bulletin_loader is None:
        bulletin_loader = partial(build_bulletin, provider_factory=partial(OpenLigaDBProvider, timeout_seconds=5))
    timed = bulletin_loader(day)
    if (timed.get("day") != day.isoformat() or timed.get("source") != "OpenLigaDB"
            or timed.get("licence") != LICENCE or timed.get("licence_url") != LICENCE_URL):
        raise ValueError("BULLETIN_SOURCE_SCOPE")
    if len(timed["matches"]) >= 200:
        raise ValueError("TIMED_BULLETIN_SCOPE_LIMIT")
    reads = ArchiveReads(store, SOURCE_READS, deadline=monotonic() + 75)
    domestic = domestic_loader(reads, day, now, live_loader=lambda _: timed)
    issues = [*timed["failures"], *domestic["blocked_leagues"], *domestic["failures"]]
    issues.extend({"league_id": league, "reason": "NO_APPROVED_CURRENT_FIXTURE_SOURCE"}
                  for league in ("pt.1", "nl.1", "sco.1"))
    records = []
    by_native = {r["provider_match_id"]: r for r in timed["matches"] if r["league_id"] == "de.bl1"}
    for row in timed["matches"]:
        if row["league_id"].startswith("uefa."):
            records.append(timed_match(row, domestic["season"], timed))
    for row in domestic["matches"]:
        if row["source"] != "OpenLigaDB" or not row["kickoff_time"]:
            if not any(i["league_id"] == row["league_id"] and i["reason"] == "KICKOFF_TIME_UNPROVEN" for i in issues):
                issues.append({"league_id": row["league_id"], "reason": "KICKOFF_TIME_UNPROVEN"})
            continue
        raw = by_native.get(row["source_match_id"])
        if raw is not None:
            records.append(timed_match(raw, domestic["season"], timed))
    # Yesterday's Bundesliga matches keep their canonical and native source identities separate.
    current_native = {r["native"] for r in records}
    for row in by_native.values():
        start = utc(row["start_time"])
        if (start is not None and start.astimezone(ISTANBUL).date() < day and
                start >= now - timedelta(hours=WINDOW_HOURS + 2) and row["provider_match_id"] not in current_native):
            records.append(timed_match(row, domestic["season"], timed))
    ids = Counter(record["native"] for record in records)
    if any(n > 1 for n in ids.values()):
        issues.append({"league_id": "all", "reason": "AMBIGUOUS_PROVIDER_ID"})
    records = [r for r in records if ids[r["native"]] == 1 and
               day - timedelta(days=2) <= date.fromisoformat(r["date"]) <= day]
    records.sort(key=lambda item: (not item["league"].startswith("uefa."), item["kickoff"], item["native"]))
    if len(records) > MAX_MATCHES:
        raise ValueError("BULLETIN_MATCH_LIMIT")
    quota = {"r2_calls": reads.calls.total(), "r2_limit": SOURCE_READS,
             "provider_call_limits": PROVIDER_BUDGET,
             "throttled_sources": sorted({e["league_id"] for e in issues if e["reason"] in
                                          {"SOURCE_COOLDOWN", "SOURCE_REQUEST_THROTTLED", "SOURCE_RATE_LIMITED"}})}
    return records, issues, quota, [r for r in domestic["matches"] if r["date"] == day.isoformat()]


def active_rows(fixtures, day):
    return normalize_matches([
        {"provider_match_id": f["native"], "league_id": f["league"], "league_name": f["league_name"],
         "season": f["season"], "home_team": f["home_team"], "away_team": f["away_team"], "start_time": f["kickoff"],
         # Upstream FINISHED is held until score corroboration.
         "status": "UNKNOWN" if f["status"] == "FINISHED" else f["status"]}
        for f in fixtures if f["date"] == day.isoformat() and f["licence"] == LICENCE
    ], provider="openligadb")


def final_candidate(fixture, now):
    kickoff = utc(fixture["kickoff"])
    observed = utc(fixture["observed_at"])
    final = pair(fixture["score"])
    if (fixture["status"] != "FINISHED" or final is None or kickoff is None or observed is None
            or not kickoff + timedelta(minutes=80) <= observed <= now or fixture["licence"] != LICENCE):
        return None, "EXPLICIT_FINAL_REQUIRED"
    # A cup terminal score can include extra time or penalties; this input does
    # not identify regulation time. Only the reviewed Bundesliga pair is eligible.
    if fixture["league"] != "de.bl1":
        return None, "INDEPENDENT_REGULATION_SOURCE_MISSING"
    try:
        pin = source_for(fixture["league"], fixture["season"])
        receipt, rows = approved_catalog(pin)
    except Exception:
        return None, "CORROBORATOR_UNAVAILABLE"
    matches = [r for r in rows if r["date"] == fixture["date"] and
               fixture_pair(r, "de.bl1") == fixture_pair(fixture, "de.bl1")]
    if len(matches) != 1 or pair(matches[0].get("regulation")) is None or pin.licence != "CC0-1.0":
        return None, "INDEPENDENT_REGULATION_SOURCE_MISSING"
    if pair(matches[0]["regulation"]) != final:
        return None, "FINAL_SCORE_CONFLICT"
    half = pair(fixture["half_time"])
    if half is not None and any(h > f for h, f in zip(half, final)):
        half = None
    return {"status": "FINAL_VERIFIED", "fixture_id": fixture["id"], "native": fixture["native"],
            **{key: fixture[key] for key in ("date", "league", "season", "kickoff", "home_team", "away_team")},
            "verified_at": now.isoformat(), "score": list(final), "half_time": list(half) if half else None,
            **dict.fromkeys((*METRICS, "referee")), "technical_state": "LICENSED_MATCH_SOURCE_UNAVAILABLE",
            "sources": [{"provider": "openligadb", "url": fixture["source_url"], "licence": LICENCE,
                         "licence_url": LICENCE_URL, "sha256": digest(canonical(fixture))},
                        {"provider": "openfootball", "url": pin.url, "licence": pin.licence,
                         "licence_url": pin.licence_url, "sha256": receipt["raw_sha256"]}]}, None


def recent_rows(session, now):
    return session.scalars(select(ActiveMatch).where(ActiveMatch.provider == "openligadb",
                           ActiveMatch.start_time >= now - timedelta(hours=WINDOW_HOURS + 2),
                           ActiveMatch.start_time < now + timedelta(days=1))
                           .order_by(ActiveMatch.start_time).limit(501)).all()


def attach_final(session, active, final, manifest):
    prior = session.scalar(select(MatchResult).where(MatchResult.match_id == active.id).with_for_update())
    score = final["score"]
    if prior and prior.status == "FINAL":
        if (prior.home_score, prior.away_score) != tuple(score):
            raise ValueError("SQL_FINAL_SCORE_CONFLICT")
        return
    if prior is None:
        prior = MatchResult(match_id=active.id, provider="openligadb", provider_result_id=active.provider_match_id)
        session.add(prior)
    prior.status, prior.verified_at = "FINAL", utc(final["verified_at"])
    prior.home_score, prior.away_score = score
    prior.result_source = f"V6 independent R2 {manifest['sha256']}"
    active.status = "FINISHED"


def find_archive(store, final):
    stem = final["key"].removesuffix("-" + final["sha256"] + ".parquet")
    return read_final(store, stem + ".json")


def archive_matches(session, store, fixtures, now):
    active = {r.provider_match_id: r for r in recent_rows(session, now)}
    if len(active) > 500:
        raise ValueError("ACTIVE_MATCH_LIMIT")
    counts, holds = Counter(), Counter()
    def hold(item, reason):
        holds[reason] += 1
        evidence = {"fixture_id": item["id"], "league": item["league"], "date": item["date"],
                    "reason": reason, "source_sha256": digest(canonical(item)), "observed_at": item["observed_at"]}
        key = f"{ROOT}quarantine/date={item['date']}/{key_for(item['id'] + '|' + reason)}.json"
        put_checked(store, key, canonical(evidence), "application/json", accept_existing=True)

    for item in fixtures:
        if item["status"] != "FINISHED":
            continue
        match = active.get(item["native"])
        if (match is None or utc(match.start_time) != utc(item["kickoff"]) or match.season != item["season"]
                or match.league_id != item["league"] or fixture_pair(
                    {"home_team": match.home_team, "away_team": match.away_team}, match.league_id)
                    != fixture_pair(item, item["league"])):
            hold(item, "ACTIVE_FIXTURE_IDENTITY_MISMATCH")
            continue
        final, reason = final_candidate(item, now)
        if final is None:
            hold(item, reason)
            continue
        prior = session.scalar(select(MatchResult).where(MatchResult.match_id == match.id).with_for_update())
        if prior and prior.status == "FINAL" and (prior.home_score, prior.away_score) != tuple(final["score"]):
            hold(item, "SQL_FINAL_SCORE_CONFLICT")
            continue
        manifest = archive_final(store, final)
        verified = find_archive(store, manifest)
        attach_final(session, match, verified, manifest)
        counts["verified_archives"] += 1
        counts["settled_predictions"] += int(settle_prediction(store, verified))
    return counts, holds


def prediction_receipts(store, day):
    for obj in store.list_objects_bounded(f"{ROOT}predictions/date={day}/", 250):
        body, info = read_checked(store, obj.key)
        prediction = validate_prediction(body, info)
        if prediction["date"] != day.isoformat() or obj.key.rsplit("/", 1)[-1] != key_for(prediction["fixture_id"]) + ".json":
            raise ValueError("PREDICTION_DAY_SCOPE")
        yield obj.key


def archive_summary(store, today):
    settlements, predictions, candidates = [], set(), []
    pending, daily = 0, 0
    for offset in range(90):
        day = today - timedelta(days=offset)
        for key in prediction_receipts(store, day):
            predictions.add((day, key.rsplit("/", 1)[-1]))
            daily += int(offset == 0)
        for obj in store.list_objects_bounded(f"{ROOT}settlements/date={day}/", 250):
            body, _ = read_checked(store, obj.key)
            record = json.loads(body)
            tail = obj.key.rsplit("/", 1)[-1]
            pred, _ = read_checked(store, f"{ROOT}predictions/date={day}/{tail}")
            if (record["date"] != day.isoformat() or (day, tail) not in predictions
                    or pred is None or digest(pred) != record["prediction_sha256"]):
                raise ValueError("SETTLEMENT_PREDICTION_LINK")
            settlements.append(record)
            predictions.remove((day, tail))
        if offset >= 3:
            continue
        for obj in store.list_objects_bounded(f"{ROOT}proof/date={day}/", 250):
            body, _ = read_checked(store, obj.key)
            record = json.loads(body)
            # Exact day/league/season provenance is validated again by read_final.
            path = (f"{ROOT}archive/season={record['season']}/league={record['league']}/"
                    f"date={day}/{key_for(record['fixture_id'])}.json")
            if store.head_object(path) is None:
                pending += 1
                continue
            verified = read_final(store, path)
            if verified["status"] == "FINAL_VERIFIED":
                candidates.append({"fixture_id": record["fixture_id"], "verified_at": record["verified_at"],
                                   "native": record["native"], "archive_sha256": json.loads(read_checked(store, path)[0])["sha256"],
                                   "kickoff": record["kickoff"], "league": record["league"]})
    return performance(settlements, today), len(predictions), candidates, pending, daily


def process(session, store, phase, now, *, collector=collect, archive_factory=Archive, current_clock=clock):
    day = now.astimezone(ISTANBUL).date()
    report = {"phase": phase, "day": day.isoformat(), "started_at": now.isoformat(), "status": "SUCCESS",
              "policy_hours": WINDOW_HOURS, "records_deleted": 0}
    if phase == "report":
        scores, pending, verified, incomplete, daily = archive_summary(store, day)
        terminal = session.execute(select(ActiveMatch.provider_match_id, MatchResult.result_source)
                                   .join(MatchResult, MatchResult.match_id == ActiveMatch.id)
                                   .where(ActiveMatch.provider == "openligadb", ActiveMatch.status == "FINISHED",
                                          MatchResult.status == "FINAL", MatchResult.verified_at.is_not(None),
                                          ActiveMatch.start_time >= now - timedelta(days=3),
                                          ActiveMatch.start_time <= now - timedelta(hours=WINDOW_HOURS))
                                   .limit(500)).all()
        sql_receipts = dict(terminal)
        report.update(performance=scores, pending_predictions=pending, incomplete_archives=incomplete,
                      daily_predictions=daily,
                      retention_candidates=[{**f, "action": "KEEP"} for f in verified
                                            if sql_receipts.get(f["native"]) == f"V6 independent R2 {f['archive_sha256']}"])
    else:
        fixtures, issues, quota, bulletin = collector(store, day, now)
        if issues:
            report["status"] = "PARTIAL"
        data = active_rows(fixtures, day)
        _, skipped = upsert_matches(session, data, now=now, preserve_finished=True, retention_hours=WINDOW_HOURS)
        report.update(bulletin_issues=issues, quota=quota, timed_fixtures=len(data),
                      calendar_fixtures=len(bulletin), skipped_fixtures=skipped)
        if phase == "tick":
            counts, holds = archive_matches(session, store, fixtures, current_clock())
            report.update(counts)
            report["final_holds"] = dict(holds)
            if holds:
                report["status"] = "PARTIAL"
            upcoming = [r for r in fixtures if r["status"] == "SCHEDULED" and current_clock() < utc(r["kickoff"]) <= now + timedelta(hours=3)]
            decisions = Counter()
            if upcoming:
                archive = archive_factory(day)
                report["historical_rows"] = len(archive.rows)
                for fixture in upcoming:
                    analysis = archive.analyze(
                        {"id": fixture["id"], "date": fixture["date"], "competition": fixture["league"],
                         "kickoff": fixture["kickoff"],
                         "teams": [{"team": fixture["home_team"]}, {"team": fixture["away_team"]}]}, day)
                    decisions[capture_prediction(store, fixture, analysis, archive.tournament,
                                                 APPROVED_MANIFEST_SHA256, now=current_clock())] += 1
            report["prediction_decisions"] = dict(decisions)
        report["daily_predictions"] = sum(1 for _ in prediction_receipts(store, day))
        pending = session.scalar(select(func.count()).select_from(ActiveMatch).where(
            ActiveMatch.provider == "openligadb", ActiveMatch.start_time >= now - timedelta(hours=WINDOW_HOURS + 2),
            ActiveMatch.start_time < now, ActiveMatch.status.not_in(("CANCELLED", "POSTPONED", "ABANDONED")),
            ~select(MatchResult.id).where(
                MatchResult.match_id == ActiveMatch.id, MatchResult.status == "FINAL",
                MatchResult.result_source.like("V6 independent R2 %"),
            ).exists()))
        report["pending_final_verification"] = pending
    report["active_matches"] = len(recent_rows(session, now))
    return report


def execute(engine, store, phase, run_id, *, runner=process, current_clock=clock):
    if phase not in PHASES or not re.fullmatch(r"[a-zA-Z0-9-]{1,64}", run_id):
        raise ValueError("JOB_SCOPE")
    now = current_clock()
    identity = f"{JOB_PREFIX}{phase}:{run_id}"
    with engine.connect() as lock:
        if not lock.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": LOCK_ID}):
            return {"status": "SKIPPED", "reason": "ALREADY_RUNNING"}
        try:
            with Session(engine) as state:
                state.execute(update(JobRun).where(JobRun.job_type.in_([JOB_PREFIX + p for p in PHASES]),
                              JobRun.status == "RUNNING").values(status="FAILED", finished_at=now,
                                                                 error_code="INTERRUPTED"))
                job = state.scalar(select(JobRun).where(JobRun.idempotency_key == identity))
                if job and job.status in ("SUCCESS", "PARTIAL"):
                    return {"status": "SKIPPED", "reason": "ALREADY_COMPLETED"}
                if job is None:
                    job = JobRun(idempotency_key=identity, job_type=JOB_PREFIX + phase)
                    state.add(job)
                job.started_at, job.finished_at, job.status, job.error_code = now, None, "RUNNING", None
                state.commit()
                job_id = job.id
            try:
                with Session(engine) as session, session.begin():
                    report = runner(session, store, phase, now)
                report["finished_at"] = current_clock().isoformat()
                report_key = f"{ROOT}reports/phase={phase}/date={report['day']}/{run_id}.json"
                body, _ = put_checked(store, report_key, canonical(report), "application/json", accept_existing=True)
                report = json.loads(body)
            except Exception as exc:
                with Session(engine) as state, state.begin():
                    job = state.get(JobRun, job_id)
                    job.status, job.error_code, job.finished_at = "FAILED", type(exc).__name__.upper(), current_clock()
                raise
            with Session(engine) as state, state.begin():
                job = state.get(JobRun, job_id)
                job.finished_at, job.status = current_clock(), report["status"]
                job.records_seen = report.get("timed_fixtures", 0)
                job.records_written = report.get("verified_archives", 0)
                job.records_skipped = report.get("pending_final_verification", 0)
            return report
        finally:
            lock.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK_ID})


def worker_config():
    cfg = get_settings()
    if (getenv("V6_DAILY_AUTOMATION_ENABLED") != "1" or cfg.auto_retention_delete_enabled
            or cfg.operational_delete_enabled):
        raise PermissionError("V6_DAILY_WRITE_GATES_CLOSED")
    names = ("DATABASE_URL", "R2_ENDPOINT", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET")
    values = {name.lower(): getenv(f"V6_DAILY_{name}") for name in names}
    if not all(values.values()) or values["r2_bucket"] != BUCKET:
        raise PermissionError("DEDICATED_V6_DAILY_CONNECTIONS_REQUIRED")
    return cfg.model_copy(update=values)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase", choices=PHASES)
    p.add_argument("--apply", action="store_true")
    p.add_argument("--run-id")
    args = p.parse_args()
    if args.apply and not args.run_id:
        p.error("--apply requires --run-id")
    cfg = worker_config() if args.apply else get_settings()
    store = R2ObjectStore(settings=cfg, client_config=Config(connect_timeout=3, read_timeout=6,
                                                            retries={"total_max_attempts": 2}))
    try:
        if store.bucket != BUCKET:
            raise ValueError("V6_BUCKET_MISMATCH")
        if args.apply:
            url = cfg.database_url.replace("postgresql://", "postgresql+psycopg://", 1)
            engine = create_engine(url, connect_args={"connect_timeout": 5,
                                   "options": "-c statement_timeout=10000 -c lock_timeout=5000"}, pool_pre_ping=True)
            try:
                report = execute(engine, store, args.phase, args.run_id)
            finally:
                engine.dispose()
        else:
            now = clock()
            day = now.astimezone(ISTANBUL).date()
            fixtures, issues, quota, bulletin = collect(store, day, now)
            report = {"status": "READ_ONLY_REHEARSAL", "day": day.isoformat(), "current_timed_fixtures":
                          sum(f["date"] == day.isoformat() for f in fixtures), "scoped_fixtures": len(fixtures),
                      "calendar_fixtures": len(bulletin), "issues": issues, "quota": quota}
        print(json.dumps(report, ensure_ascii=False, default=str), flush=True)
    finally:
        store.client.close()


if __name__ == "__main__":
    main()
