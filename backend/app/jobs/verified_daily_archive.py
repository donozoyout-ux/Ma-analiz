"""V4.5: plan and rehearse a verified Bundesliga FINAL result archive.

The archive is not scheduled and cannot write to a live R2 store. One
independent verification timestamp and a separately corroborated FINAL are
required before a result becomes eligible. Omitted stats are never zeroed.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
import json
import re
from typing import Any
from uuid import UUID

from sqlalchemy import select

from app.models import ActiveMatch, ActiveStatistic, MatchResult
from app.jobs.es_en_season_r2 import archive_verified, canonical
from app.storage.archive import archive_partition
from app.storage.r2 import InMemoryObjectStore, parquet_bytes, parquet_rows


LEAGUE = "de.bl1"
SEASON = "2026-2027"
MAX_MATCHES = 20
TECHNICAL_NAMES = {"Corner Kicks", "Yellow Cards", "Red Cards"}
BUCKET = "sdfgdsgdg"


def _iso(value: datetime, *, sqlite_fixture: bool = False) -> str:
    if value.tzinfo is None:
        # SQLite drops timezone offsets when roundtripping aware UTC test values;
        # production PostgreSQL must always provide timezone-aware timestamps.
        if not sqlite_fixture:
            raise ValueError("UNVERIFIED_TIMESTAMP_TIMEZONE")
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _day_bounds(day: date) -> tuple[datetime, datetime]:
    from zoneinfo import ZoneInfo
    start = datetime.combine(day, time.min, tzinfo=ZoneInfo("Europe/Istanbul"))
    return start.astimezone(timezone.utc), (start + timedelta(days=1)).astimezone(timezone.utc)


def _confirmed_receipt(match, result, receipt, kickoff: str, verified: str) -> bool:
    """Require two source-identity-specific, licensed FINAL evidence records.

    A set verified_at in PostgreSQL alone is NOT independent corroboration.
    This function only validates operator-supplied proof; it does not fetch
    external sources or make a persistence/production rollout decision.
    """
    if not isinstance(receipt, dict):
        return False
    if (receipt.get("match_id") != str(match.id)
            or receipt.get("kickoff") != kickoff
            or receipt.get("verified_at") != verified
            or receipt.get("home_team") != match.home_team
            or receipt.get("away_team") != match.away_team
            or receipt.get("score") != [result.home_score, result.away_score]):
        return False
    sources = receipt.get("sources")
    if not isinstance(sources, list) or not 2 <= len(sources) <= 4:
        return False
    observed = []
    unique = set()
    for source in sources:
        if not isinstance(source, dict):
            return False
        provider = source.get("provider")
        source_id = source.get("source_match_id")
        if (provider not in {"openligadb", "openfootball", "goaloo"}
                or not isinstance(source_id, str) or not source_id
                or provider in unique
                or source.get("status") != "FINAL"
                or source.get("score") != [result.home_score, result.away_score]
                or source.get("home_team") != match.home_team
                or source.get("away_team") != match.away_team
                or source.get("licence") not in {"ODbL-1.0", "CC0-1.0"}
                or not isinstance(source.get("source_url"), str)
                or not source["source_url"].startswith("https://")
                or not re.fullmatch(r"[a-f0-9]{64}", str(source.get("source_sha256", "")))):
            return False
        try:
            seen = datetime.fromisoformat(source["observed_at"])
            if seen.tzinfo is None:
                return False
            seen = seen.astimezone(timezone.utc)
            if not datetime.fromisoformat(kickoff) < seen <= datetime.fromisoformat(verified):
                return False
        except (ValueError, KeyError, TypeError):
            return False
        unique.add(provider)
        observed.append(seen)
    return (match.provider in unique
            and any(source["provider"] == match.provider
                    and source["source_match_id"] == match.provider_match_id
                    for source in sources)
            and len(unique) >= 2
            and max(observed) == datetime.fromisoformat(verified))


def plan_verified_finals(session, day: date, *, limit: int = MAX_MATCHES, verification_receipts=None,
                         match_id: UUID | None = None) -> dict[str, Any]:
    """Read SQL only. Never promote one-provider FINAL to independently verified."""
    if (type(day) is not date or type(limit) is not int or not 1 <= limit <= MAX_MATCHES
            or match_id is not None and not isinstance(match_id, UUID)):
        raise ValueError("INVALID_DAILY_ARCHIVE_SCOPE")
    start, end = _day_bounds(day)
    query = select(ActiveMatch).where(
        ActiveMatch.league_id == LEAGUE,
        ActiveMatch.season == SEASON,
        ActiveMatch.start_time >= start, ActiveMatch.start_time < end,
    )
    if match_id is not None:
        query = query.where(ActiveMatch.id == match_id)
    matches = session.scalars(query.order_by(ActiveMatch.start_time, ActiveMatch.id).limit(limit + 1)).all()
    if len(matches) > limit:
        return {"status": "MATCH_LIMIT_EXCEEDED", "day": day.isoformat(),
                "rows": [], "rejected": [], "plan_sha256": None, "sql_writes": 0, "r2_put": "NOT_RUN"}
    rows, rejected = [], []
    sqlite_fixture = session.get_bind().dialect.name == "sqlite"
    for match in matches:
        result = session.scalar(select(MatchResult).where(MatchResult.match_id == match.id))
        if (match.status != "FINISHED" or result is None or result.status != "FINAL"
                or result.verified_at is None
                or result.home_score is None or result.away_score is None):
            rejected.append({"match_id": str(match.id), "reason": "FINAL_NOT_INDEPENDENTLY_VERIFIED"})
            continue
        if (not isinstance(result.home_score, int) or isinstance(result.home_score, bool)
                or not isinstance(result.away_score, int) or isinstance(result.away_score, bool)
                or min(result.home_score, result.away_score) < 0):
            rejected.append({"match_id": str(match.id), "reason": "INVALID_SCORE"})
            continue
        try:
            kickoff = _iso(match.start_time, sqlite_fixture=sqlite_fixture)
            verified = _iso(result.verified_at, sqlite_fixture=sqlite_fixture)
            if datetime.fromisoformat(verified) <= datetime.fromisoformat(kickoff):
                raise ValueError("VERIFICATION_BEFORE_KICKOFF")
        except ValueError:
            rejected.append({"match_id": str(match.id), "reason": "INVALID_VERIFICATION_TIME"})
            continue
        if (result.provider not in {"openligadb", "goaloo", "openfootball"}
                or not result.result_source or not str(result.provider_result_id or "")):
            rejected.append({"match_id": str(match.id), "reason": "RESULT_PROVENANCE_MISSING"})
            continue
        proof = (verification_receipts or {}).get(str(match.id), result.verification_receipt)
        if not _confirmed_receipt(match, result, proof, kickoff, verified):
            rejected.append({"match_id": str(match.id), "reason": "INDEPENDENT_SOURCE_PROOF_MISSING"})
            continue
        stats = session.scalars(select(ActiveStatistic).where(
            ActiveStatistic.match_id == match.id,
            ActiveStatistic.name.in_(sorted(TECHNICAL_NAMES)),
        )).all()
        technical: dict[str, Any] = {}
        bad_stats = False
        for stat in stats:
            if (stat.name in technical or stat.period != "ftstat"
                    or not stat.verified_at or not stat.observed_at
                    or not stat.source_url.startswith("https://") or not stat.permission_reference
                    or stat.licence not in {"ODbL-1.0", "CC0-1.0"}
                    or stat.unit != "count"
                    or stat.home_value is None or stat.away_value is None
                    or stat.home_value < 0 or stat.away_value < 0
                    or stat.home_value != int(stat.home_value)
                    or stat.away_value != int(stat.away_value)):
                bad_stats = True
                break
            try:
                observed = _iso(stat.observed_at, sqlite_fixture=sqlite_fixture)
                stat_verified = _iso(stat.verified_at, sqlite_fixture=sqlite_fixture)
                if (not kickoff < observed <= stat_verified or stat_verified < verified):
                    bad_stats = True
                    break
            except ValueError:
                bad_stats = True
                break
            technical[stat.name] = {
                "home": int(stat.home_value), "away": int(stat.away_value),
                "provider": stat.provider, "observed_at": observed,
                "verified_at": stat_verified, "source_url": stat.source_url,
                "licence": stat.licence, "permission_reference": stat.permission_reference, "status": "VERIFIED",
            }
        if bad_stats:
            rejected.append({"match_id": str(match.id), "reason": "TECHNICAL_CONFLICT_OR_PROVENANCE"})
            continue
        rows.append({
            "match_id": str(match.id), "provider": match.provider,
            "provider_match_id": match.provider_match_id, "league_id": LEAGUE,
            "season": SEASON, "home_team": match.home_team, "away_team": match.away_team,
            "start_time": kickoff, "status": "FINAL",
            "home_score": result.home_score, "away_score": result.away_score,
            "result_provider": result.provider, "result_provider_id": result.provider_result_id,
            "result_source": result.result_source, "verified_at": verified,
            "verification_receipt": json.dumps(proof, sort_keys=True, ensure_ascii=False),
            "technical": json.dumps(technical, sort_keys=True, ensure_ascii=False),
            "technical_status": "PARTIAL" if technical else "NOT_PROVIDED",
            "odds_status": "NOT_VERIFIED", "handicap_status": "NOT_VERIFIED",
        })
    rows.sort(key=lambda row: (row["start_time"], row["match_id"]))
    payload = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {
        "status": "READY" if rows and not rejected else "PARTIAL" if rows else "NO_VERIFIED_FINALS",
        "league": LEAGUE, "season": SEASON, "day": day.isoformat(),
        "verified_results": len(rows), "rejected": rejected, "rows": rows,
        "plan_sha256": sha256(payload).hexdigest() if rows and not rejected else None,
        "sql_writes": 0, "r2_put": "NOT_RUN",
    }


def rehearse_verified_archive(session, day: date, *,
                             approval_sha256: str | None = None,
                             store: InMemoryObjectStore | None = None,
                             verification_receipts=None, match_id: UUID | None = None) -> dict[str, Any]:
    """Exercise immutable Parquet + readback in memory; never touch production R2."""
    report = plan_verified_finals(session, day, verification_receipts=verification_receipts, match_id=match_id)
    if report["status"] != "READY" or not approval_sha256 or report["plan_sha256"] != approval_sha256:
        return {**{k: v for k, v in report.items() if k != "rows"},
                "archive_status": "NOT_RUN", "reason": "PLAN_NOT_APPROVED_OR_INCOMPLETE"}
    if store is None:
        store = InMemoryObjectStore()
    if type(store) is not InMemoryObjectStore:
        raise PermissionError("IN_MEMORY_ARCHIVE_ONLY")
    checksum = report["plan_sha256"]
    part = f"match-{match_id}-sha{checksum}" if match_id is not None else f"sha{checksum[:32]}"
    key = f"verified-match-results-v1/season={SEASON}/league={LEAGUE}/date={day.isoformat()}/part={part}.parquet"
    manifest_name = f"manifest-match-{match_id}.json" if match_id is not None else "manifest.json"
    manifest_key = key.rsplit("/", 1)[0] + "/" + manifest_name
    expected = parquet_bytes(report["rows"])
    manifest = canonical({"schema": "verified-match-results-manifest-v1", "day": day.isoformat(),
                          "league": LEAGUE, "season": SEASON, "plan_sha256": checksum,
                          "parquet_key": key, "sha256": sha256(expected).hexdigest(),
                          "row_count": len(report["rows"]), "size": len(expected)})
    if store.head_object(manifest_key) is not None:
        archive_verified(store, manifest_key, manifest, "application/json")
    receipt = archive_partition(
        store, dataset="verified-match-results-v1", season=SEASON,
        league=LEAGUE, day=day, rows=report["rows"],
        part=part, retries=1,
    )
    payload = store.get_object(receipt.key)
    decoded = parquet_rows(payload)
    if decoded != report["rows"]:
        raise IOError("ARCHIVE_RESTORE_MISMATCH")
    if receipt.key != key or receipt.checksum != sha256(expected).hexdigest():
        raise IOError("ARCHIVE_MANIFEST_PARQUET_MISMATCH")
    checked_manifest = archive_verified(store, manifest_key, manifest, "application/json")
    return {
        **{k: v for k, v in report.items() if k != "rows"},
        "archive_status": "VERIFIED_IN_MEMORY", "archive_key": receipt.key,
        "archive_sha256": receipt.checksum, "archive_rows": receipt.row_count,
        "manifest_key": manifest_key, "manifest_sha256": checked_manifest["sha256"],
        "r2_put": "NOT_RUN", "sql_writes": 0,
    }
