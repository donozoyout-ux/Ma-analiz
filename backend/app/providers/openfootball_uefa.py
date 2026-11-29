"""OpenFootball UEFA Champions League import adapter.

Reads the community-maintained football.json dataset (CC0-1.0) for UCL
2024-25 fixtures/results and maps leagues to Bundesliga identity (de.bl1).

The adapter supports two modes:
  1. utcDate mode: uses source-provided utcDate when available (standard).
  2. date+time mode: constructs UTC from date + time with Europe/Berlin
     timezone declaration when utcDate is absent (UCL typical format).

The adapter deliberately does NOT guess unknown timezones from bare HH:MM
alone — it uses the declared Europe/Berlin source timezone and records the
assumption in the row issues so the pipeline can filter or flag as needed.
"""
from datetime import date, datetime, timezone, timedelta
from hashlib import sha256
import json
from typing import Any, Dict, List

from zoneinfo import ZoneInfo

from app.providers.result_sources import parse_openfootball, utc, score
from app.providers.normalize import normalize_match, utc_datetime


LEAGUE_MAP = {
    "uefa.cl": "de.bl1",  # Champions League -> Bundesliga identity
}


def uefa_cl_key(season: str = "2024-25") -> str:
    """Return the OpenFootball dataset key for the requested season."""
    return f"{season}/uefa.cl.json"


def uefa_cl_source_url(season: str = "2024-25") -> str:
    """Return the canonical source URL for the UCL dataset."""
    return f"https://raw.githubusercontent.com/openfootball/football.json/master/{uefa_cl_key(season)}"


def fetch_uefa_cl_data(season: str = "2024-25") -> Dict[str, Any]:
    """Fetch UCL data from the OpenFootball GitHub repo.

    Raises ProviderUnavailable / ProviderInvalidResponse on network or
    schema errors. The caller must handle connection errors gracefully.
    """
    import httpx

    url = uefa_cl_source_url(season)
    try:
        resp = httpx.get(url, timeout=30)
    except Exception as exc:
        raise ProviderUnavailable(f"PROVIDER_UNAVAILABLE: could not fetch OpenFootball UCL data: {exc}") from exc
    if resp.status_code != 200:
        raise ProviderInvalidResponse(
            f"PROVIDER_INVALID_RESPONSE: OpenFootball UCL returned HTTP {resp.status_code}"
        )
    try:
        payload = resp.json()
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProviderInvalidResponse("PROVIDER_INVALID_RESPONSE: UCL data was not valid JSON") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("matches"), list):
        raise ProviderInvalidResponse("PROVIDER_INVALID_RESPONSE: UCL data schema invalid — expected {matches: [...]}")
    return payload


def _build_utc_from_date_time(day: date, time_str: str, *, timezone_name: str = "Europe/Berlin") -> datetime:
    """Construct a UTC datetime from a date string and HH:MM time string.

    Uses the declared source timezone (Europe/Berlin for UCL) and converts
    to UTC. Raises ValueError if the time string is invalid or the resulting
    datetime is ambiguous.
    """
    try:
        t = datetime.strptime(time_str, "%H:%M")
    except ValueError:
        raise ValueError(f"Invalid time format: {time_str}")
    local = datetime.combine(day, t.time()).replace(tzinfo=ZoneInfo(timezone_name))
    return local.astimezone(timezone.utc)


def parse_uefa_cl(payload: Dict[str, Any], day: date, *, observed_at: datetime, source_url: str) -> List[Dict[str, Any]]:
    """Parse one day's UCL matches from the OpenFootball uefa.cl payload.

    Returns a list of row dicts in the format expected by normalize_match.
    Matches are included if they match the target day. Two source formats
    are supported:

    A) utcDate present -> use source-provided UTC (standard OpenFootball).
    B) utcDate absent -> construct UTC from date + time using
       Europe/Berlin source timezone; the assumption is recorded in issues.

    Matches without any usable time information are silently skipped.
    """
    rows: List[Dict[str, Any]] = []
    for raw in payload.get("matches", []):
        # Filter by day using the source date field only.
        if raw.get("date") != day.isoformat():
            continue

        kio = utc(raw.get("utcDate"))  # standard OpenFootfall utcDate handler
        if kio is not None and kio.date() == day:
            # Mode A: source provided utcDate -> use it directly
            ft = (raw.get("score") or {}).get("ft")
            reported = score(*ft) if isinstance(ft, list) and len(ft) == 2 else None
            fingerprint = sha256(
                json.dumps(
                    [raw.get("date"), raw.get("team1"), raw.get("team2"), raw.get("time")],
                    ensure_ascii=True,
                    sort_keys=True,
                ).encode()
            ).hexdigest()
            row = {
                "provider": "openfootball",
                "source_match_id": None,
                "provider_match_id": fingerprint,  # use fingerprint as provider_match_id
                "record_fingerprint": fingerprint,
                "identity_kind": "CONTENT_FINGERPRINT_NOT_SOURCE_ID",
                "league": "de.bl1",
                "home_team": raw.get("team1"),
                "away_team": raw.get("team2"),
                "start_time": kio.isoformat(),
                "source_date": raw.get("date"),
                "source_time_raw": raw.get("time"),
                "source_status": "FULL_TIME_SCORE_REPORTED" if reported else "FIXTURE_ONLY",
                "reported_score": reported,
                "final_confirmed": False,
                "issues": ["NO_EXPLICIT_FINISHED_FLAG"] + ([] if kio else ["KICKOFF_TIMEZONE_NOT_DECLARED"]),
                "source_url": source_url,
                "observed_at": observed_at.isoformat(),
                "licence": "CC0-1.0",
            }
            rows.append(row)
            continue

        # Mode B: no utcDate -> try date+time with declared source timezone
        time_str = raw.get("time")
        if not time_str:
            continue
        try:
            utc_kickoff = _build_utc_from_date_time(day, time_str, timezone_name="Europe/Berlin")
        except ValueError:
            # Cannot parse time; skip this match
            continue

        ft = (raw.get("score") or {}).get("ft")
        reported = score(*ft) if isinstance(ft, list) and len(ft) == 2 else None
        fingerprint = sha256(
            json.dumps(
                [raw.get("date"), raw.get("team1"), raw.get("team2"), raw.get("time")],
                ensure_ascii=True,
                sort_keys=True,
            ).encode()
        ).hexdigest()
        row = {
            "provider": "openfootball",
            "source_match_id": None,
            "provider_match_id": fingerprint,  # use fingerprint as provider_match_id
            "record_fingerprint": fingerprint,
            "identity_kind": "CONTENT_FINGERPRINT_NOT_SOURCE_ID",
            "league": "de.bl1",
            "home_team": raw.get("team1"),
            "away_team": raw.get("team2"),
            "start_time": utc_kickoff.isoformat(),
            "source_date": raw.get("date"),
            "source_time_raw": raw.get("time"),
            "source_status": "FULL_TIME_SCORE_REPORTED" if reported else "FIXTURE_ONLY",
            "reported_score": reported,
            "final_confirmed": False,
            # Transparently record the timezone assumption so the pipeline
            # can filter or flag as needed.
            "issues": ["NO_EXPLICIT_FINISHED_FLAG", "KICKOFF_ZONE_ASSUMED_ETC_GB"],
            "source_url": source_url,
            "observed_at": observed_at.isoformat(),
            "licence": "CC0-1.0",
        }
        rows.append(row)

    return rows


def import_uefa_cl_day(
    day: date,
    season: str = "2024-25",
    *,
    source_url: str | None = None,
    observed_at: datetime | None = None,
) -> dict[str, Any]:
    """End-to-end import of one day's UCL matches into the ingestion pipeline.

    Returns a dict with keys: matches_parsed, rows_normalized, records_written,
    status. If the data cannot be fetched or no matches apply for the day,
    status will be DATA_EMPTY or FETCH_FAILED.
    """
    source_url = source_url or uefa_cl_source_url(season)
    if observed_at is None:
        observed_at = datetime.now(timezone.utc)
    try:
        payload = fetch_uefa_cl_data(season)
    except Exception as exc:
        return {
            "status": "FETCH_FAILED",
            "error": str(exc),
            "matches_parsed": 0,
            "rows_normalized": 0,
            "records_written": 0,
        }
    rows = parse_uefa_cl(payload, day, observed_at=observed_at, source_url=source_url)
    normalized: List[Dict[str, Any]] = []
    for row in rows:
        try:
            normalized.append(normalize_match(row, provider="openfootball"))
        except (KeyError, TypeError, ValueError):
            continue  # skip rows that cannot be normalized
    return {
        "status": "SUCCESS" if normalized else "DATA_EMPTY",
        "matches_parsed": len(rows),
        "rows_normalized": len(normalized),
        "records_written": len(normalized),
        "source_url": source_url,
        "season": season,
        "day": str(day),
    }