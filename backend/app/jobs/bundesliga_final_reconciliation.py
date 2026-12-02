"""Discover recent SQL finals and reconcile them with approved independent evidence."""
from datetime import date, datetime, time, timedelta, timezone
import re

from sqlalchemy import select

from app.analysis.football_data_corroboration import name_key
from app.jobs.bundesliga_verified_batch_archive import BatchArchiveBlocked, archive_one
from app.jobs.bundesliga_verified_runner import collect
from app.jobs.independent_result_persistence import VerificationBlocked, verify_bundesliga_result
from app.models import ActiveMatch, MatchResult
from app.providers.football_data_org import FootballDataFailure
from app.providers.result_sources import utc
from app.storage.lifecycle import aware


def reconcile(session, store=None, *, day=None, now=None, collector=collect, dry_run=True,
              approval=None, source_terms_reviewed=False):
    """Scan one recent UTC date and up to ten results. Fail closed on overflow."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise VerificationBlocked("UTC_TIMESTAMP_REQUIRED")
    now = now.astimezone(timezone.utc)
    if not dry_run and (approval != "BUNDESLIGA_FINAL_RECONCILIATION" or
                        source_terms_reviewed is not True or store is None):
        raise VerificationBlocked("RECONCILIATION_APPROVAL_AND_SOURCE_TERMS_REQUIRED")
    day = day or now.date() - timedelta(days=1)
    if not now.date() - timedelta(days=2) <= day <= now.date():
        raise VerificationBlocked("RECONCILIATION_DATE_OUT_OF_SCOPE")
    start = datetime.combine(day, time.min, timezone.utc)
    end = min(start + timedelta(days=1), now)
    pairs = session.execute(select(ActiveMatch, MatchResult).join(
        MatchResult, MatchResult.match_id == ActiveMatch.id
    ).where(
        ActiveMatch.provider == "openligadb", MatchResult.provider == "openligadb",
        ActiveMatch.league_id == "de.bl1", ActiveMatch.season == "2026-2027",
        ActiveMatch.start_time >= start, ActiveMatch.start_time < end,
        ActiveMatch.status == "FINISHED", MatchResult.status == "FINAL",
    ).order_by(ActiveMatch.start_time, ActiveMatch.id).limit(11)).all()
    if len(pairs) > 10:
        raise VerificationBlocked("RECONCILIATION_SCOPE_OVERFLOW")

    observations = {}
    unavailable_sources = {}
    results = []
    for match, result in pairs:
        match_id = str(match.id)
        try:
            if result.verified_at is None:
                round_name = re.fullmatch(r"([1-9]|[12][0-9]|3[0-4])\. Spieltag", match.round or "")
                if not round_name:
                    raise VerificationBlocked("MATCHDAY_NOT_IDENTIFIED")
                scope = (aware(match.start_time).date(), int(round_name[1]))
                if scope not in observations and scope not in unavailable_sources:
                    try:
                        observations[scope] = collector(*scope, now=now)
                    except FootballDataFailure as exc:
                        unavailable_sources[scope] = (
                            "FOOTBALL_DATA_TOKEN_NOT_CONFIGURED"
                            if str(exc) == "FOOTBALL_DATA_TOKEN_NOT_CONFIGURED"
                            else "FOOTBALL_DATA_SOURCE_UNAVAILABLE"
                        )
                    except (ValueError, OSError):
                        unavailable_sources[scope] = "INDEPENDENT_SOURCE_UNAVAILABLE"
                if scope in unavailable_sources:
                    raise VerificationBlocked(unavailable_sources[scope])
                primary, secondary = observations[scope]
                first = [row for row in primary if str(row.get("source_match_id")) == match.provider_match_id]
                if len(first) != 1:
                    raise VerificationBlocked("PRIMARY_IDENTITY_NOT_UNIQUE")
                # The verifier enforces exact kickoff and normalized team names.
                peer = [row for row in secondary
                        if utc(row.get("start_time")) == aware(match.start_time)
                        and name_key(row.get("home_team")) == name_key(match.home_team)
                        and name_key(row.get("away_team")) == name_key(match.away_team)]
                if len(peer) == 1 and sum(row.get("source_match_id") == peer[0].get("source_match_id")
                                          for row in secondary) != 1:
                    raise VerificationBlocked("SECONDARY_IDENTITY_NOT_UNIQUE")
                verification = verify_bundesliga_result(session, store, first, peer, now=now,
                                                       dry_run=dry_run, live_approved=not dry_run)
                if dry_run:
                    results.append({
                        "match_id": match_id, "status": verification["status"],
                        "source_evidence": "PASS", "independent_final": "NOT_VERIFIED",
                        "r2_archive": "NOT_VERIFIED", "history_api": "NOT_VERIFIED",
                        "source_reuse": "PASS" if source_terms_reviewed is True else "NOT_VERIFIED",
                    })
                    continue
            if store is None:
                raise VerificationBlocked("STORED_EVIDENCE_READBACK_REQUIRED")
            results.append(archive_one(session, store, match, result, now=now, live=not dry_run))
        except (BatchArchiveBlocked, VerificationBlocked) as exc:
            # A dry-run session belongs to the caller's read-only transaction.
            # Rolling it back here could drop the connection-level READ ONLY guard.
            if not dry_run:
                session.rollback()
            results.append({"match_id": match_id, "status": "HELD", "reason": str(exc)})
        except Exception:
            if not dry_run:
                session.rollback()
            results.append({"match_id": match_id, "status": "HELD",
                            "reason": "RECONCILIATION_DEPENDENCY_FAILED"})
    status = "NO_ELIGIBLE_FINALS"
    if results:
        status = "PARTIAL" if any(row["status"] == "HELD" for row in results) else (
            "DRY_RUN_READY" if dry_run else "SUCCESS"
        )
    return {"day": day.isoformat(),
            "status": status,
            "dry_run": dry_run, "sql_delete": False, "results": results}


def main():
    """Command-line entry point deliberately runs with a read-only SQL transaction."""
    import argparse
    from contextlib import ExitStack
    import json

    from app.core.config import get_settings
    from app.jobs.retention import storage_session
    from app.storage.r2 import R2ObjectStore

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", type=date.fromisoformat)
    args = parser.parse_args()
    settings = get_settings()
    if (settings.auto_retention_delete_enabled or settings.operational_delete_enabled
            or not settings.database_url_valid):
        print(json.dumps({"status": "BLOCKED", "reason": "READ_ONLY_CONFIG_REQUIRED"}))
        return 2
    try:
        with ExitStack() as resources:
            session = resources.enter_context(storage_session(settings, readonly=True))
            store = R2ObjectStore(settings=settings) if settings.r2_configured else None
            if store is not None:
                resources.callback(store.client.close)
            report = reconcile(session, store, day=args.day)
    except Exception:
        print(json.dumps({"status": "BLOCKED", "reason": "RECONCILIATION_UNAVAILABLE"}))
        return 2
    print(json.dumps(report))
    return 0 if report["status"] in {"SUCCESS", "DRY_RUN_READY", "NO_ELIGIBLE_FINALS"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
