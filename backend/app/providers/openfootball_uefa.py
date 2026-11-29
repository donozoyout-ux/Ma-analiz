"""Read-only OpenFootball UEFA Champions League daily source evidence.

This adapter does NOT persist to PostgreSQL or R2. A score.ft observation is
not independently verified as FINAL. Bare HH:MM is not a UTC timestamp:
the archive writer must reject rows without corroborated kick-off UTC.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from hashlib import sha256
import json
from typing import Any

from app.providers.base import ProviderInvalidResponse, ProviderUnavailable
from app.providers.normalize import normalize_match
from app.providers.result_sources import score, utc
from app.providers.source_policy import SOURCES

LEAGUE_ID = "uefa.cl"
LEAGUE_NAME = "UEFA Champions League"
SOURCE_DATASET = "2024-25/uefa.cl.json"
SOURCE_URL = (
    "https://raw.githubusercontent.com/openfootball/football.json/master/"
    + SOURCE_DATASET
)
SOURCE_NAME = "UEFA Champions League 2024/25"
SOURCE_LICENSE = "CC0-1.0"
MAX_BYTES = 2_000_000


def canonical_season(season: str) -> str:
    if season not in {"2024-25", "2024-2025"}:
        raise ValueError("UNREVIEWED_OPENFOOTBALL_UEFA_SEASON")
    return "2024-2025"


def uefa_cl_key(season: str = "2024-25") -> str:
    canonical_season(season)
    return SOURCE_DATASET


def uefa_cl_source_url(season: str = "2024-25") -> str:
    canonical_season(season)
    return SOURCE_URL


def _validate_payload(payload: Any) -> dict:
    if (
        not isinstance(payload, dict)
        or payload.get("name") != SOURCE_NAME
        or not isinstance(payload.get("matches"), list)
    ):
        raise ProviderInvalidResponse("OPENFOOTBALL_UEFA_SCHEMA_OR_COMPETITION_INVALID")
    return payload


def fetch_uefa_cl_data(season: str = "2024-25") -> dict:
    """Read one pinned competition/season resource; never make R2/SQL writes."""
    import httpx

    if not SOURCES["openfootball_uefa"].get("download_enabled", False):
        raise ProviderUnavailable("OPENFOOTBALL_SOURCE_POLICY_BLOCKED")
    url = uefa_cl_source_url(season)
    try:
        response = httpx.get(url, timeout=30, follow_redirects=False)
    except httpx.RequestError as exc:
        raise ProviderUnavailable("OPENFOOTBALL_UNREACHABLE") from exc
    if response.status_code != 200:
        raise ProviderUnavailable("OPENFOOTBALL_HTTP_NOT_200")
    if len(response.content) > MAX_BYTES:
        raise ProviderInvalidResponse("OPENFOOTBALL_BODY_TOO_LARGE")
    try:
        payload = response.json()
    except (ValueError, UnicodeDecodeError) as exc:
        raise ProviderInvalidResponse("OPENFOOTBALL_JSON_INVALID") from exc
    return _validate_payload(payload)


def _fingerprint(raw: dict) -> str:
    identity = [
        LEAGUE_ID,
        "2024-2025",
        raw.get("date"),
        raw.get("team1"),
        raw.get("team2"),
        raw.get("time"),
    ]
    return sha256(json.dumps(identity, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def parse_uefa_cl(
    payload: dict, day: date, *, observed_at: datetime, source_url: str
) -> list[dict[str, Any]]:
    """Preserve real 2024-25 UCL date+score evidence; never fabricate kickoff UTC."""
    _validate_payload(payload)
    if not isinstance(observed_at, datetime) or observed_at.tzinfo is None or observed_at.utcoffset() is None:
        raise ValueError("OBSERVATION_MUST_HAVE_TIMEZONE")
    if not isinstance(day, date):
        raise ValueError("INVALID_DAY")
    if source_url != SOURCE_URL:
        raise ValueError("OPENFOOTBALL_UEFA_SOURCE_URL_NOT_ALLOWLISTED")

    rows = []
    seen = set()
    for raw in payload["matches"]:
        if not isinstance(raw, dict):
            raise ProviderInvalidResponse("OPENFOOTBALL_MATCH_SCHEMA_INVALID")
        if raw.get("date") != day.isoformat():
            continue
        home, away = raw.get("team1"), raw.get("team2")
        if (
            not isinstance(home, str) or not home.strip()
            or not isinstance(away, str) or not away.strip()
            or home.strip() == away.strip()
        ):
            raise ProviderInvalidResponse("OPENFOOTBALL_TEAM_IDENTITY_INVALID")
        raw_ft = (raw.get("score") or {}).get("ft")
        reported = score(*raw_ft) if isinstance(raw_ft, list) and len(raw_ft) == 2 else None
        if raw_ft is not None and reported is None:
            raise ProviderInvalidResponse("OPENFOOTBALL_SCORE_INVALID")

        raw_utc = raw.get("utcDate")
        kickoff = utc(raw_utc) if raw_utc is not None else None
        if raw_utc is not None and kickoff is None:
            raise ProviderInvalidResponse("OPENFOOTBALL_UTC_DATE_INVALID")

        key = _fingerprint(raw)
        if key in seen:
            raise ProviderInvalidResponse("OPENFOOTBALL_DUPLICATE_SOURCE_FINGERPRINT")
        seen.add(key)

        issues = ["NO_EXPLICIT_FINISHED_FLAG"]
        if kickoff is None:
            issues.append("KICKOFF_TIMEZONE_NOT_DECLARED")
        if reported is None:
            issues.append("NO_FULL_TIME_SCORE")
        rows.append({
            "provider": "openfootball",
            "source_match_id": None,
            "provider_match_id": key,
            "record_fingerprint": key,
            "identity_kind": "CONTENT_FINGERPRINT_NOT_SOURCE_ID",
            "league": LEAGUE_ID,
            "league_id": LEAGUE_ID,
            "league_name": LEAGUE_NAME,
            "season": "2024-2025",
            "home_team": home.strip(),
            "away_team": away.strip(),
            "start_time": kickoff.isoformat() if kickoff is not None else None,
            "source_date": day.isoformat(),
            "source_time_raw": raw.get("time"),
            "source_status": "FULL_TIME_SCORE_REPORTED" if reported is not None else "FIXTURE_ONLY",
            "reported_score": reported,
            "status": "UNKNOWN",
            "final_confirmed": False,
            "source_final_confirmed": False,
            "issues": issues,
            "source_url": SOURCE_URL,
            "observed_at": observed_at.astimezone(timezone.utc).isoformat(),
            "licence": SOURCE_LICENSE,
        })
    return rows


def import_uefa_cl_day(
    day: date,
    season: str = "2024-25",
    *,
    source_url: str | None = None,
    observed_at: datetime | None = None,
) -> dict[str, Any]:
    """Read-only adapter report. NEVER imply R2 writes from normalization."""
    canonical_season(season)
    if source_url is not None and source_url != SOURCE_URL:
        raise ValueError("OPENFOOTBALL_UEFA_SOURCE_URL_NOT_ALLOWLISTED")
    observed_at = observed_at or datetime.now(timezone.utc)
    try:
        payload = fetch_uefa_cl_data(season)
        rows = parse_uefa_cl(payload, day, observed_at=observed_at, source_url=SOURCE_URL)
    except (ProviderInvalidResponse, ProviderUnavailable, ValueError) as exc:
        return {
            "status": "SOURCE_BLOCKED",
            "error_code": exc.code if hasattr(exc, "code") else str(exc),
            "matches_found": 0,
            "matches_parsed": 0,
            "rows_normalized": 0,
            "records_written": 0,
            "r2_files_written": 0,
            "live_upload": "NOT_RUN",
        }

    normalized = []
    for row in rows:
        if row["start_time"] is None:
            continue
        normalized.append(normalize_match(row, provider="openfootball"))
    missing_kickoff = sum(row["start_time"] is None for row in rows)
    return {
        "status": (
            "SOURCE_EMPTY" if not rows else
            "BLOCKED_MISSING_UTC_KICKOFF" if missing_kickoff else
            "READ_ONLY_SOURCE_READY"
        ),
        "source": "openfootball",
        "league_id": LEAGUE_ID,
        "season": "2024-2025",
        "day": day.isoformat(),
        "source_url": SOURCE_URL,
        "licence": SOURCE_LICENSE,
        "matches_found": len(rows),
        "matches_parsed": len(rows),
        "full_time_scores_reported": sum(row["reported_score"] is not None for row in rows),
        "kickoff_utc_missing": missing_kickoff,
        "rows_normalized": len(normalized),
        "records_written": 0,
        "r2_files_written": 0,
        "sha256_status": "SOURCE_FINGERPRINTS_ONLY_NOT_R2_CHECKSUM",
        "live_upload": "NOT_RUN",
    }
