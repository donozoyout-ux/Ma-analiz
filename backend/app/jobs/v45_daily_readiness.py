"""Read-only V4.5 daily SQL readiness report. Never schedules or mutates data."""
from __future__ import annotations

import argparse
from datetime import date, datetime
import json
import os
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.models import ActiveMatch, MatchResult, ActiveStatistic
from app.jobs.verified_daily_archive import _day_bounds, LEAGUE, SEASON, MAX_MATCHES

ISTANBUL = ZoneInfo("Europe/Istanbul")


def inspect_daily_readiness(session, day: date, *, provider_match_id: str | None = None,
                            max_matches: int = MAX_MATCHES) -> dict:
    """Summarize read-only SQL state; verified_at is never treated as a second source."""
    if type(day) is not date or not 1 <= max_matches <= MAX_MATCHES:
        raise ValueError("INVALID_READINESS_SCOPE")
    if provider_match_id is not None and (not provider_match_id.isdigit() or len(provider_match_id) > 16):
        raise ValueError("INVALID_PROVIDER_MATCH_ID")
    start, end = _day_bounds(day)
    stmt = select(ActiveMatch).where(
        ActiveMatch.league_id == LEAGUE,
        ActiveMatch.season == SEASON,
        ActiveMatch.start_time >= start,
        ActiveMatch.start_time < end,
    )
    if provider_match_id is not None:
        stmt = stmt.where(ActiveMatch.provider == "openligadb",
                          ActiveMatch.provider_match_id == provider_match_id)
    matches = session.scalars(stmt.order_by(ActiveMatch.start_time, ActiveMatch.id).limit(max_matches + 1)).all()
    if len(matches) > max_matches:
        return {"status": "BLOCKED", "reason": "MATCH_LIMIT_EXCEEDED", "day": day.isoformat(),
                "league": LEAGUE, "sql_writes": 0, "r2_put": "NOT_RUN", "rows": []}
    rows = []
    for match in matches:
        result = session.scalar(select(MatchResult).where(MatchResult.match_id == match.id))
        stats = session.scalars(select(ActiveStatistic).where(
            ActiveStatistic.match_id == match.id)).all()
        rows.append({
            "match_id": str(match.id),
            "provider_match_id": match.provider_match_id,
            "home_team": match.home_team,
            "away_team": match.away_team,
            "kickoff": match.start_time.isoformat(),
            "match_status": match.status,
            "score_status": (
                "NO_RESULT" if result is None
                else "FINAL_SINGLE_SOURCE_OR_UNPROVEN" if result.status == "FINAL" and result.verified_at is None
                else "FINAL_MARKED_VERIFIED_IN_SQL_PROOF_REQUIRED" if result.status == "FINAL"
                else "NOT_FINAL"),
            "home_score": result.home_score if result is not None else None,
            "away_score": result.away_score if result is not None else None,
            "verified_at": result.verified_at.isoformat() if result is not None and result.verified_at else None,
            "technical_rows": len(stats),
            "technical_status": "PRESENT_REQUIRES_PROVENANCE_REVIEW" if stats else "NOT_PROVIDED",
            "odds_status": "NOT_ASSESSED",
            "handicap_status": "NOT_ASSESSED",
        })
    return {"status": "READ_ONLY_CHECKED", "day": day.isoformat(),
            "league": LEAGUE, "season": SEASON, "rows": rows,
            "matches": len(rows),
            "finished": sum(row["match_status"] == "FINISHED" for row in rows),
            "results_with_scores": sum(row["home_score"] is not None and row["away_score"] is not None for row in rows),
            "sql_verified_markers_not_independent_proof": sum(
                row["score_status"] == "FINAL_MARKED_VERIFIED_IN_SQL_PROOF_REQUIRED" for row in rows),
            "technical_rows": sum(row["technical_rows"] for row in rows),
            "sql_writes": 0, "r2_put": "NOT_RUN", "cron": "NOT_ENABLED",
            "delete": "NOT_RUN", "model_publication": "NOT_RUN"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", type=date.fromisoformat,
                        default=datetime.now(ISTANBUL).date())
    parser.add_argument("--provider-match-id")
    args = parser.parse_args(argv)
    # Dedicated read-only connection is mandatory, never default to production DATABASE_URL.
    url = os.environ.get("V45_READ_DATABASE_URL")
    if not url:
        print(json.dumps({"status": "BLOCKED", "reason": "READ_ONLY_DATABASE_URL_REQUIRED",
                          "sql_writes": 0, "r2_put": "NOT_RUN"}))
        return 2
    from app.core.config import Settings
    from app.jobs.retention import storage_session
    cfg = Settings(_env_file=None, database_url=url)
    if not cfg.database_url_valid:
        print(json.dumps({"status": "BLOCKED", "reason": "INVALID_READ_ONLY_DATABASE_URL",
                          "sql_writes": 0, "r2_put": "NOT_RUN"}))
        return 2
    try:
        with storage_session(cfg, readonly=True) as session:
            report = inspect_daily_readiness(session, args.day,
                                             provider_match_id=args.provider_match_id)
    except Exception:
        print(json.dumps({"status": "BLOCKED", "reason": "READ_ONLY_DATABASE_UNAVAILABLE",
                          "sql_writes": 0, "r2_put": "NOT_RUN"}))
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "READ_ONLY_CHECKED" else 2


if __name__ == "__main__":
    raise SystemExit(main())
