"""CC0 OpenFootball Turkish Süper Lig 2025/26 source observations.

Provider identity is tr.1, never de.bl1 or a Goaloo numeric league ID.
The upstream JSON supplies date/time without a UTC offset or explicit finality.
No guesswork about Europe/Berlin, Europe/Istanbul or a FINAL status is allowed.
"""
from __future__ import annotations

from datetime import date
from hashlib import sha256
import json
import re

from app.providers.base import ProviderInvalidResponse, ProviderUnavailable
from app.providers.result_sources import score
from app.providers.source_policy import SOURCES

LEAGUE_ID = "tr.1"
LEAGUE_NAME = "Turkish Süper Lig"
SEASON = "2025-2026"
SOURCE_NAME = "Turkish Süper Lig 2025/26"
SOURCE_LICENSE = "CC0-1.0"
SOURCE_FILE = "2025-26/tr.1.json"
# Pin the exact upstream commit whose 306 fixtures / 90 source FT scores
# were reviewed, so reruns do not silently rewrite historical source evidence.
SOURCE_COMMIT = "e6744429ee395bc86f247348c6184bb08d4eb361"
SOURCE_URL = (
    "https://raw.githubusercontent.com/openfootball/football.json/"
    + SOURCE_COMMIT + "/" + SOURCE_FILE
)
MAX_BYTES = 2_000_000


def canonical_season(season: str) -> str:
    if season not in {"2025-26", SEASON}:
        raise ValueError("OPENFOOTBALL_TR_UNREVIEWED_SEASON")
    return SEASON


def fetch_source(season: str = SEASON) -> dict:
    """Fetch exactly one pinned, policy-reviewed CC0 season resource."""
    import httpx

    canonical_season(season)
    policy = SOURCES["openfootball_tr_2025"]
    if not policy.get("download_enabled", False) or policy.get("download_scope") != SOURCE_FILE:
        raise ProviderUnavailable("OPENFOOTBALL_TR_SOURCE_POLICY_BLOCKED")
    try:
        response = httpx.get(SOURCE_URL, timeout=30, follow_redirects=False)
    except httpx.RequestError as exc:
        raise ProviderUnavailable("OPENFOOTBALL_TR_SOURCE_UNAVAILABLE") from exc
    if response.status_code != 200:
        raise ProviderUnavailable("OPENFOOTBALL_TR_SOURCE_HTTP_ERROR")
    if len(response.content) > MAX_BYTES:
        raise ProviderInvalidResponse("OPENFOOTBALL_TR_BODY_TOO_LARGE")
    try:
        return _check_payload(response.json())
    except (ValueError, UnicodeDecodeError) as exc:
        raise ProviderInvalidResponse("OPENFOOTBALL_TR_SOURCE_JSON_INVALID") from exc


def _check_payload(payload: dict) -> dict:
    if (not isinstance(payload, dict) or payload.get("name") != SOURCE_NAME
            or not isinstance(payload.get("matches"), list)):
        raise ProviderInvalidResponse("OPENFOOTBALL_TR_SCHEMA_OR_LEAGUE_MISMATCH")
    return payload


def _fingerprint(row: dict) -> str:
    stable = [LEAGUE_ID, SEASON, row.get("date"), row.get("team1"),
              row.get("team2"), row.get("time")]
    return sha256(json.dumps(stable, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


def parse_day(payload: dict, day: date) -> list[dict]:
    """Parse a day; missing scores remain null and bare time remains unqualified."""
    _check_payload(payload)
    if type(day) is not date:
        raise ValueError("OPENFOOTBALL_TR_INVALID_DAY")
    rows: list[dict] = []
    seen: set[str] = set()
    for raw in payload["matches"]:
        if not isinstance(raw, dict):
            raise ProviderInvalidResponse("OPENFOOTBALL_TR_ROW_INVALID")
        if raw.get("date") != day.isoformat():
            continue
        home, away, source_time = raw.get("team1"), raw.get("team2"), raw.get("time")
        if not all(isinstance(s, str) and s.strip() for s in (home, away)) or home.strip() == away.strip():
            raise ProviderInvalidResponse("OPENFOOTBALL_TR_TEAMS_INVALID")
        if source_time is not None and (
            not isinstance(source_time, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", source_time)
        ):
            raise ProviderInvalidResponse("OPENFOOTBALL_TR_TIME_INVALID")
        utc_stamp = raw.get("utcDate")
        if utc_stamp is not None:
            # Unexpected new schema: review explicitly rather than invent meanings.
            raise ProviderInvalidResponse("OPENFOOTBALL_TR_UNREVIEWED_UTC_SCHEMA")
        raw_score = raw["score"].get("ft") if isinstance(raw.get("score"), dict) else None
        ft = score(*raw_score) if isinstance(raw_score, list) and len(raw_score) == 2 else None
        if raw_score is not None and ft is None:
            raise ProviderInvalidResponse("OPENFOOTBALL_TR_SCORE_INVALID")
        fingerprint = _fingerprint(raw)
        if fingerprint in seen:
            raise ProviderInvalidResponse("OPENFOOTBALL_TR_DUPLICATE_IDENTITY")
        seen.add(fingerprint)
        rows.append({
            "league_id": LEAGUE_ID,
            "league_name": LEAGUE_NAME,
            "season": SEASON,
            "source": "openfootball",
            "source_fingerprint": fingerprint,
            "source_date": day.isoformat(),
            "source_time_raw": source_time,
            "start_time_utc": None,
            "home_team": home.strip(),
            "away_team": away.strip(),
            "source_score_ft": ft,
            "source_reported_score": ft is not None,
            "source_status": "SOURCE_FT_SCORE_REPORTED" if ft is not None else "FIXTURE_ONLY",
            "final_confirmed": False,
            "utc_kickoff_verified": False,
            "source_url": SOURCE_URL,
            "source_snapshot_commit": SOURCE_COMMIT,
            "licence": SOURCE_LICENSE,
        })
    return rows


def source_summary(payload: dict) -> dict:
    """Observe all fixtures without treating CC0 score observations as final proof."""
    _check_payload(payload)
    dates = sorted({m.get("date") for m in payload["matches"] if isinstance(m, dict) and isinstance(m.get("date"), str)})
    scored = sum(1 for row in payload["matches"] if isinstance(row, dict)
                 and isinstance(row.get("score"), dict)
                 and isinstance(row["score"].get("ft"), list)
                 and len(row["score"]["ft"]) == 2)
    return {
        "status": "SOURCE_READ_ONLY",
        "league": LEAGUE_ID,
        "season": SEASON,
        "source_url": SOURCE_URL,
        "licence": SOURCE_LICENSE,
        "fixtures": len(payload["matches"]),
        "source_ft_score_rows": scored,
        "fixtures_without_ft": len(payload["matches"]) - scored,
        "source_days": len(dates),
        "kickoff_timezone_verified": False,
        "independent_finals_verified": 0,
        "r2_files_written": 0,
        "live_upload": "NOT_RUN",
    }
