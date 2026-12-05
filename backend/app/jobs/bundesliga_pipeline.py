"""Phase D: Safe Bundesliga match ingestion pipeline and automation controls.

Safety Constraints:
- HARD GATE: Refuses to execute if auto_retention_delete_enabled or operational_delete_enabled is True.
- Gated by bundesliga_ingest_enabled (default: False).
- Defaults to dry_run=True.
- Quota and cost enforcement on requests, matches, and R2 operations.
- Preserves UUIDs on updates; never changes primary keys.
- Strictly ODbL 1.0 license attribution.
- Emits push notification event contracts for downstream delivery.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import hashlib
import re
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models import ActiveMatch, MatchResult
from app.notifications.events import (
    MatchEventPayload,
    MatchEventType,
    create_match_event,
)
from app.providers.identity import deduplicate_scope, fixture_key
from app.providers.openligadb import ATTRIBUTION, LICENCE, LICENCE_URL, OpenLigaDBProvider
from app.storage.archive import SQLArchiveTracker, archive_partition
from app.storage.quota import QuotaExceededError, get_quota_tracker, DurableQuotaTracker
from app.storage.r2 import ObjectStore, parquet_bytes

ISTANBUL = ZoneInfo("Europe/Istanbul")


class PipelineSafetyError(RuntimeError):
    """Raised when safety constraints or gates are violated."""
    code: str = "SAFETY_VIOLATION"


def check_pipeline_safety_gates(settings: Settings) -> None:
    """Enforce absolute safety constraints."""
    if getattr(settings, "auto_retention_delete_enabled", False):
        raise PipelineSafetyError("SAFETY_VIOLATION: auto_retention_delete_enabled must be False")
    if getattr(settings, "operational_delete_enabled", False):
        raise PipelineSafetyError("SAFETY_VIOLATION: operational_delete_enabled must be False")


def run_bundesliga_ingest_pipeline(
    target_day: date,
    matchday: int | None = None,
    *,
    dry_run: bool | None = None,
    settings: Settings | None = None,
    session: Session | None = None,
    store: ObjectStore | None = None,
    provider: OpenLigaDBProvider | None = None,
    stage_observations: bool = False,
    clock=None,
    initial_match_ids: dict[str, UUID] | None = None,
) -> dict[str, Any]:
    cfg = settings or get_settings()
    clock = clock or (lambda: datetime.now(timezone.utc))
    check_pipeline_safety_gates(cfg)
    if initial_match_ids and not stage_observations:
        raise PipelineSafetyError("INITIAL_IDENTITIES_REQUIRE_OBSERVATION_STAGE")

    # Determine dry run mode: must be explicitly disabled and config must allow
    is_dry_run = dry_run if dry_run is not None else getattr(cfg, "bundesliga_ingest_dry_run", True)
    is_enabled = getattr(cfg, "bundesliga_ingest_enabled", False)

    if not is_dry_run and not is_enabled:
        raise PipelineSafetyError("PIPELINE_DISABLED: bundesliga_ingest_enabled must be True for live execution")

    # No production-shaped write may silently use the historical demo matchday
    # or omit archival storage. Keep these checks before any provider/SQL I/O.
    if not is_dry_run:
        if matchday is not None and (not isinstance(matchday, int) or isinstance(matchday, bool) or not 1 <= matchday <= 34):
            raise PipelineSafetyError("INVALID_MATCHDAY: Bundesliga matchday must be 1..34")
        # Automatic day scope is restricted to current or past dates, never to arbitrary future guesses.
        if matchday is None and (target_day > clock().astimezone(ISTANBUL).date() or target_day.year not in (2026, 2027)):
            raise PipelineSafetyError("INVALID_DAY_SCOPE: automatic daily ingest must be in the pilot season and not future-dated")
        if store is None and not stage_observations:
            raise PipelineSafetyError("ARCHIVE_STORE_REQUIRED: SQL-only Bundesliga ingest is forbidden")
        if stage_observations and (matchday is not None or store is not None):
            raise PipelineSafetyError("OBSERVATION_STAGE_REQUIRES_DAILY_SQL_SCOPE")

    if is_dry_run:
        from app.jobs.bundesliga_dryrun import run_bundesliga_dryrun
        return run_bundesliga_dryrun(target_day, matchday if matchday is not None else 10, settings=cfg, session=session, provider=provider)

    # Isolated or Live Execution with Session
    if session is None:
        raise ValueError("Database session required for non-dry-run execution")

    # Production runs must use one durable PostgreSQL quota ledger shared across
    # restarts and workers. SQLite in-memory remains isolated test-only.
    db_engine = session.get_bind()
    quota = (DurableQuotaTracker(cfg, db_engine)
             if db_engine.dialect.name == "postgresql" else get_quota_tracker(cfg))
    own_provider = provider is None
    p = provider or OpenLigaDBProvider(
        base_url=getattr(cfg, "openligadb_base_url", "https://api.openligadb.de"),
        timeout_seconds=getattr(cfg, "openligadb_timeout_seconds", 10.0),
        requests_per_minute=getattr(cfg, "openligadb_requests_per_minute", 1),
    )

    report: dict[str, Any] = {
        "operation": "BUNDESLIGA_PIPELINE_EXECUTION",
        "dry_run": False,
        "target_day": target_day.isoformat(),
        "target_matchday": matchday,
        "scope_mode": "DAILY" if matchday is None else "MATCHDAY",
        "league": "de.bl1",
        "season": "2026-2027",
        "attribution": ATTRIBUTION,
        "inserted_matches": 0,
        "updated_matches": 0,
        "persisted_results": 0,
        "events_generated": [],
        "archive_receipt": None,
        "status": "COMPLETED",
        "errors": [],
    }

    try:
        if isinstance(quota, DurableQuotaTracker):
            quota.reserve_request(1)
        else:
            quota.check_request_quota(1)
            quota.record_request(1)

        season_year = target_day.year if target_day.month >= 7 else target_day.year - 1
        if matchday is None:
            # Daily mode does not assume that a fixed historical matchday is current.
            # Provider filters kickoff dates in Europe/Istanbul.
            fetched = p.get_matches(target_day)
        else:
            fetched = p.get_matchdata_by_group("bl1", season_year, matchday)
        unique_matches, duplicates = deduplicate_scope(fetched)
        if stage_observations:
            from app.jobs.verified_daily_archive import MAX_MATCHES
            if duplicates or len(unique_matches) > MAX_MATCHES:
                raise PipelineSafetyError("AMBIGUOUS_OR_OVERSIZED_SOURCE_FIXTURES")

        if isinstance(quota, DurableQuotaTracker):
            quota.reserve_matches(len(unique_matches))
        else:
            quota.check_matches_quota(len(unique_matches))
            quota.record_matches(len(unique_matches))

        now = clock()
        archive_rows: list[dict[str, Any]] = []

        for m in unique_matches:
            p_id = str(m["provider_match_id"])
            stmt = select(ActiveMatch).where(
                (ActiveMatch.provider == "openligadb") &
                (ActiveMatch.provider_match_id == p_id)
            )
            match_row = session.scalars(stmt).one_or_none()
            is_new = match_row is None

            start_dt = m["start_time"] if isinstance(m["start_time"], datetime) else datetime.fromisoformat(str(m["start_time"]))
            status = m["status"]
            result_state = "FINAL"
            if stage_observations:
                observed = m.get("source_observed_at")
                if (m.get("provider") != "openligadb" or m.get("league_id") != "de.bl1"
                        or m.get("season") != f"{season_year}-{season_year+1}" or not p_id.isascii() or not p_id.isdecimal()
                        or start_dt.utcoffset() is None or start_dt.astimezone(ISTANBUL).date() != target_day
                        or not isinstance(observed, datetime) or observed.utcoffset() is None or observed > now
                        or not re.fullmatch(r"[a-f0-9]{64}", str(m.get("source_sha256", "")))):
                    raise PipelineSafetyError("UNVERIFIED_SOURCE_OBSERVATION")
                if status not in {"SCHEDULED", "LIVE", "FINISHED"} or status != "SCHEDULED" and observed <= start_dt:
                    raise PipelineSafetyError("SOURCE_STATUS_TIME_CONFLICT")
                if status == "LIVE" and m.get("live_verified") is not True:
                    status = "IN_PROGRESS_UNCONFIRMED"
                result_state = "SOURCE_REPORTED"
            if start_dt.tzinfo is None:
                start_dt = start_dt.replace(tzinfo=timezone.utc)

            expires_at = start_dt + timedelta(hours=48)

            if is_new:
                match_id = (initial_match_ids or {}).get(p_id) or uuid4()
                match_row = ActiveMatch(
                    id=match_id,
                    provider="openligadb",
                    provider_match_id=p_id,
                    league_id="de.bl1",
                    league_name="Bundesliga",
                    season="2026-2027",
                    home_team=m["home_team"],
                    away_team=m["away_team"],
                    start_time=start_dt,
                    status=status,
                    round=m.get("round"),
                    country="Germany",
                    sport="football",
                    expires_at=expires_at,
                )
                session.add(match_row)
                report["inserted_matches"] += 1

                # Generate MATCH_SCHEDULED notification contract
                event = create_match_event(
                    event_type=MatchEventType.MATCH_SCHEDULED,
                    match_id=match_id,
                    provider_match_id=p_id,
                    home_team=m["home_team"],
                    away_team=m["away_team"],
                    start_time=start_dt.isoformat(),
                    status="SCHEDULED",
                    occurred_at=now.isoformat(),
                )
                report["events_generated"].append(event.model_dump())
            else:
                # A stale provider reply must never reopen a previously FINISHED
                # match. Fail the daily transaction instead of archiving a
                # contradictory SCHEDULED revision.
                if match_row.status == "FINISHED" and status != "FINISHED":
                    raise PipelineSafetyError("FINAL_STATUS_REGRESSION: manual review required")
                if stage_observations and match_row.source_observed_at and observed < match_row.source_observed_at:
                    continue
                if stage_observations and match_row.status in {"LIVE", "IN_PROGRESS_UNCONFIRMED"} and status == "SCHEDULED":
                    raise PipelineSafetyError("LIVE_STATUS_REGRESSION")
                if stage_observations and match_row.status == "FINISHED" and (
                        match_row.start_time, match_row.home_team, match_row.away_team) != (
                            start_dt, m["home_team"], m["away_team"]):
                    raise PipelineSafetyError("FINISHED_IDENTITY_CONFLICT")
                # Update existing match: preserve UUID!
                match_id = match_row.id
                match_row.status = status
                match_row.start_time = start_dt
                match_row.home_team = m["home_team"]
                match_row.away_team = m["away_team"]
                match_row.round = m.get("round")
                match_row.expires_at = expires_at
                report["updated_matches"] += 1
            if stage_observations:
                match_row.source_sha256 = m["source_sha256"]
                match_row.source_observed_at = observed

            # Check if match is finished and has verified score
            if m["status"] == "FINISHED" and m.get("score") is not None:
                score = m["score"]
                res_stmt = select(MatchResult).where(MatchResult.match_id == match_id)
                res_row = session.scalars(res_stmt).one_or_none()

                if res_row is None:
                    res_row = MatchResult(
                        id=uuid4(),
                        match_id=match_id,
                        provider="openligadb",
                        provider_result_id=f"openligadb-{p_id}",
                        home_score=score[0],
                        away_score=score[1],
                        status=result_state,
                        finished_at=None if stage_observations else start_dt + timedelta(minutes=105),
                        result_source=f"{ATTRIBUTION}; {LICENCE_URL}",
                        verified_at=None,  # Single-source final observation is not independently verified.
                    )
                    session.add(res_row)
                    report["persisted_results"] += 1
                else:
                    # Never silently replace a score that another verification
                    # workflow has already certified.
                    if (res_row.verified_at is not None and
                            (res_row.home_score, res_row.away_score) != tuple(score)):
                        raise PipelineSafetyError("VERIFIED_RESULT_CONFLICT: manual review required")
                    if res_row.verified_at is None:
                        res_row.home_score = score[0]
                        res_row.away_score = score[1]
                        res_row.status = result_state
                # No RESULT_VERIFIED event: this source is only one observation.
                # Verification is performed by the separate corroboration workflow.

            # Row for Parquet archival
            if stage_observations:
                continue
            archive_rows.append({
                "match_id": str(match_id),
                "provider": "openligadb",
                "provider_match_id": p_id,
                "league_id": "de.bl1",
                "season": "2026-2027",
                "home_team": m["home_team"],
                "away_team": m["away_team"],
                "start_time": start_dt.isoformat(),
                "status": m["status"],
                "home_score": (m.get("score") or [None, None])[0],
                "away_score": (m.get("score") or [None, None])[1],
                "attribution": ATTRIBUTION,
                "licence": LICENCE,
            })

        # Reserve actual serialized archive bytes BEFORE committing SQL; never
        # approximate payload length or let a quota error partially commit SQL.
        if archive_rows:
            archive_payload = parquet_bytes(archive_rows)
            payload_size = len(archive_payload)
            # Immutable content-addressed part: later status/score changes create
            # new objects without overwriting prior verified history.
            archive_revision = hashlib.sha256(archive_payload).hexdigest()[:16]
            if isinstance(quota, DurableQuotaTracker):
                quota.reserve_r2_write(1, payload_size)
            else:
                quota.check_r2_write_quota(1, payload_size)
                quota.record_r2_write(1, payload_size)

        session.commit()

        # SQL rows deliberately remain available when R2 fails: retries must
        # repair the archive, never delete the source data.
        if archive_rows:
            receipt = archive_partition(
                store,
                tracker=SQLArchiveTracker(session),
                day=target_day,
                dataset="matches",
                season="2026-2027",
                league="de.bl1",
                rows=archive_rows,
                part=((f"openligadb-bundesliga-day{target_day:%Y%m%d}" if matchday is None
                       else f"openligadb-bundesliga-md{matchday}")
                      + f"-sha{archive_revision}"),
            )
            report["archive_receipt"] = {
                "key": receipt.key,
                "size": receipt.size,
                "row_count": receipt.row_count,
                "checksum": receipt.checksum,
            }

    except QuotaExceededError as exc:
        session.rollback()
        report["status"] = "QUOTA_EXCEEDED"
        report["errors"].append(str(exc))
    except Exception as exc:
        session.rollback()
        report["status"] = "FAILED"
        report["errors"].append(str(exc))
        raise
    finally:
        report["quota_summary"] = quota.get_summary()
        if own_provider:
            p.close()

    return report
