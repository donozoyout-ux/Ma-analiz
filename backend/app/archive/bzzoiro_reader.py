"""Read-only Bzzoiro Parquet archive adapter with strict scope, SHA-256, licence, and quarantine checks.

Supports both:
- Immutable R2 prefix: ``bzzoiro/archive/season=<season>/league=<league>/``
- Local bulk directory: ``backend/data/bzzoiro_bulk/archive/season=<season>/league=<league>/data.parquet``

Missing values remain ``None`` (never coerced to 0). Conflicting match IDs or
scores are permanently quarantined and never re-admitted on later duplicates.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import re
from typing import Any
import unicodedata
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from app.jobs.european_league_r2 import source_block

ISTANBUL = ZoneInfo("Europe/Istanbul")
BZZOIRO_R2_PREFIX = "bzzoiro/archive"
BZZOIRO_POLICY_VERSION = "Bzzoiro API Data Usage and License v4.0"
ALLOWED_LICENCES = frozenset({"bzzoiro", BZZOIRO_POLICY_VERSION})
ALLOWED_STATUSES = frozenset({"FINISHED", "FINAL", "FT"})
MAX_BZZOIRO_PARQUET_BYTES = 16 * 1024 * 1024
MAX_BZZOIRO_ROWS = 5000

BZZOIRO_LEAGUE_IDS: dict[str, str] = {
    "be.1": "14",
    "de.bl1": "5",
    "en.pl": "1",
    "es.1": "3",
    "fr.1": "6",
    "it.1": "4",
    "tr.1": "11",
}

BZZOIRO_SEASON_IDS: dict[tuple[str, str], str] = {
    ("be.1", "2024-2025"): "676",
    ("de.bl1", "2024-2025"): "227",
    ("en.pl", "2024-2025"): "336",
    ("es.1", "2024-2025"): "293",
    ("fr.1", "2024-2025"): "316",
    ("it.1", "2024-2025"): "357",
    ("tr.1", "2024-2025"): "379",
    ("be.1", "2025-2026"): "338",
    ("de.bl1", "2025-2026"): "228",
    ("en.pl", "2025-2026"): "337",
    ("es.1", "2025-2026"): "294",
    ("fr.1", "2025-2026"): "317",
    ("it.1", "2025-2026"): "358",
    ("tr.1", "2025-2026"): "380",
    ("be.1", "2026-2027"): "1327",
    ("de.bl1", "2026-2027"): "1091",
    ("en.pl", "2026-2027"): "1058",
    ("es.1", "2026-2027"): "1307",
    ("fr.1", "2026-2027"): "1311",
    ("it.1", "2026-2027"): "1375",
    ("tr.1", "2026-2027"): "1539",
}

#: V10.8 archive-scope expansion (account-holder approval, 2026-12-20, issue
#: #201 decision thread): additional licensed Bzzoiro leagues for the verified
#: v72 archive ONLY. Discovered via the licensed API and cross-verified with
#: the existing home_calendar.EXTRA mappings (en.2=12/1111, nl.1=10/1268);
#: evidence: reports/V10.8_season_discovery.json. The daily bulletin, calendar
#: and raw-partition pipelines intentionally keep using BZZOIRO_LEAGUE_IDS /
#: BZZOIRO_SEASON_IDS above, so their behaviour is unchanged.
BZZOIRO_V108_ARCHIVE_LEAGUES: dict[str, str] = {
    "en.2": "12", "en.3": "86", "en.4": "87", "de.2": "94",
    "nl.1": "10", "pt.1": "2", "sco.1": "13", "gr.1": "24",
}
BZZOIRO_V108_ARCHIVE_SEASONS: dict[tuple[str, str], str] = {
    ("en.2", "2026-2027"): "1111", ("en.3", "2026-2027"): "1655",
    ("en.4", "2026-2027"): "1674", ("de.2", "2026-2027"): "1967",
    ("nl.1", "2026-2027"): "1268", ("pt.1", "2026-2027"): "1310",
    ("sco.1", "2026-2027"): "1355", ("gr.1", "2026-2027"): "1569",
}
#: V10.9 historical-season archive scope (account-holder request, 2026-12-26/27,
#: issue #201 follow-up): the verified v72 archive previously resolved only the
#: 2024-25 .. 2026-27 seasons. To backfill card/corner history across every
#: archived league, register the historical Bzzoiro season ids. These ids were
#: discovered through the licensed API (list_seasons) and cross-verified by the
#: V10.9 collector identity gate (reports/V10.9_*); the Bzzoiro API Data Usage
#: and License v4.0 covers these historical seasons through the same API, and
#: the licence gate (bzzoiro_archive_allowed) already permits them - source_block
#: raises UNSUPPORTED_SCOPE for the pre-2024 pairs, which the gate treats as
#: allowed. The daily bulletin / calendar / raw-partition pipelines keep using
#: BZZOIRO_SEASON_IDS above, so their behaviour is unchanged.
BZZOIRO_HISTORICAL_ARCHIVE_SEASONS: dict[tuple[str, str], str] = {
    # Core seven leagues: 2021-22 .. 2023-24 (2024-25 .. 2026-27 already above).
    ("be.1", "2021-2022"): "679", ("be.1", "2022-2023"): "678", ("be.1", "2023-2024"): "677",
    ("de.bl1", "2021-2022"): "224", ("de.bl1", "2022-2023"): "225", ("de.bl1", "2023-2024"): "226",
    ("en.pl", "2021-2022"): "333", ("en.pl", "2022-2023"): "334", ("en.pl", "2023-2024"): "335",
    ("es.1", "2021-2022"): "290", ("es.1", "2022-2023"): "291", ("es.1", "2023-2024"): "292",
    ("fr.1", "2021-2022"): "313", ("fr.1", "2022-2023"): "314", ("fr.1", "2023-2024"): "315",
    ("it.1", "2021-2022"): "354", ("it.1", "2022-2023"): "355", ("it.1", "2023-2024"): "356",
    # tr.1 historical seasons stay deliberately UNMAPPED: tr.1 is licence-sensitive
    # (its 2026-27 archive entry needed a dedicated account-holder exception) and
    # test_scope_tr1_approved_and_future_stays_closed pins pre-2024 tr.1 as closed.
    # Opening tr.1 history is a separate, explicit decision - not part of V10.9.
    # Expansion eight leagues: 2021-22 .. 2025-26 (only 2026-27 was registered).
    ("en.2", "2021-2022"): "239", ("en.2", "2022-2023"): "240", ("en.2", "2023-2024"): "241",
    ("en.2", "2024-2025"): "242", ("en.2", "2025-2026"): "243",
    ("en.3", "2021-2022"): "1660", ("en.3", "2022-2023"): "1659", ("en.3", "2023-2024"): "1658",
    ("en.3", "2024-2025"): "1657", ("en.3", "2025-2026"): "1656",
    ("en.4", "2021-2022"): "1679", ("en.4", "2022-2023"): "1678", ("en.4", "2023-2024"): "1677",
    ("en.4", "2024-2025"): "1676", ("en.4", "2025-2026"): "1675",
    ("de.2", "2021-2022"): "1972", ("de.2", "2022-2023"): "1971", ("de.2", "2023-2024"): "1970",
    ("de.2", "2024-2025"): "1969", ("de.2", "2025-2026"): "1968",
    ("nl.1", "2021-2022"): "275", ("nl.1", "2022-2023"): "276", ("nl.1", "2023-2024"): "277",
    ("nl.1", "2024-2025"): "278", ("nl.1", "2025-2026"): "279",
    ("pt.1", "2021-2022"): "301", ("pt.1", "2022-2023"): "302", ("pt.1", "2023-2024"): "303",
    ("pt.1", "2024-2025"): "304", ("pt.1", "2025-2026"): "305",
    ("sco.1", "2021-2022"): "729", ("sco.1", "2022-2023"): "728", ("sco.1", "2023-2024"): "343",
    ("sco.1", "2024-2025"): "344", ("sco.1", "2025-2026"): "345",
    ("gr.1", "2021-2022"): "784", ("gr.1", "2022-2023"): "783", ("gr.1", "2023-2024"): "362",
    ("gr.1", "2024-2025"): "363", ("gr.1", "2025-2026"): "364",
}
#: V110 European top-division + second-tier expansion (account-holder request
#: 2027-01-01: "tüm liglerdeki eksik maçları tamamlayalım, Avrupa'daki tüm
#: 1. ligleri ekle"). League ids come from the licensed API catalog
#: (reports/V110_league_catalog.json, 120 leagues / 49 countries) and the
#: 2026-27 season ids from reports/V110_top_league_discovery.json (cross-checked
#: with list_events). Bzzoiro has no Croatian/Ukrainian/Russian/Serbian/Hungarian
#: catalog entries, so this is every European first division the provider covers.
#: Like the V10.8 expansion these join the display/archive identity maps; the
#: daily bulletin, calendar and raw-partition pipelines keep the core maps.
BZZOIRO_V110_LEAGUE_IDS: dict[str, str] = {
    # European top divisions not yet in scope
    "at.1": "96", "cz.1": "99", "dk.1": "84", "fi.1": "55", "pl.1": "25",
    "ro.1": "23", "sk.1": "109", "se.1": "26", "ch.1": "15", "no.1": "54",
    "bg.1": "22",
    # Second tiers of the biggest nations (active fixtures now, per discovery)
    "it.2": "100", "fr.2": "89", "nl.2": "108", "pt.2": "88",
    "es.2": "38", "tr.2": "107", "sco.2": "130",
}
BZZOIRO_V110_SEASON_IDS: dict[tuple[str, str], str] = {
    ("at.1", "2026-2027"): "1999", ("cz.1", "2026-2027"): "2065",
    ("dk.1", "2026-2027"): "1612", ("fi.1", "2026-2027"): "1446",
    ("pl.1", "2026-2027"): "1229", ("ro.1", "2026-2027"): "1396",
    ("sk.1", "2026-2027"): "2243", ("se.1", "2026-2027"): "9",
    ("ch.1", "2026-2027"): "1395", ("no.1", "2026-2027"): "1230",
    ("bg.1", "2026-2027"): "1326", ("it.2", "2026-2027"): "2084",
    ("fr.2", "2026-2027"): "1848", ("nl.2", "2026-2027"): "2220",
    ("pt.2", "2026-2027"): "1693", ("es.2", "2026-2027"): "1356",
    ("tr.2", "2026-2027"): "2201", ("sco.2", "2026-2027"): "2469",
}
#: V110 historical seasons for the archive backfill (account-holder request
#: 2027-01-01 "1 2": tick expansion + archive backfill). Source: the licensed
#: list_seasons discovery probe (reports/V110_historical_seasons.json), which
#: also re-verified the 2026 ids above with zero mismatches. Registration only;
#: collection runs batch-wise through scripts/v109_collect_history.py and is
#: published append-only after review.
BZZOIRO_V110_HISTORICAL_SEASONS: dict[tuple[str, str], str] = {
    ("at.1", "2021-2022"): "2004", ("at.1", "2022-2023"): "2003", ("at.1", "2023-2024"): "2002", ("at.1", "2024-2025"): "2001", ("at.1", "2025-2026"): "2000",
    ("bg.1", "2021-2022"): "644", ("bg.1", "2022-2023"): "643", ("bg.1", "2023-2024"): "319", ("bg.1", "2024-2025"): "320", ("bg.1", "2025-2026"): "321",
    ("ch.1", "2021-2022"): "822", ("ch.1", "2022-2023"): "821", ("ch.1", "2023-2024"): "369", ("ch.1", "2024-2025"): "370", ("ch.1", "2025-2026"): "371",
    ("cz.1", "2021-2022"): "2070", ("cz.1", "2022-2023"): "2069", ("cz.1", "2023-2024"): "2068", ("cz.1", "2024-2025"): "2067", ("cz.1", "2025-2026"): "2066",
    ("dk.1", "2021-2022"): "1617", ("dk.1", "2022-2023"): "1616", ("dk.1", "2023-2024"): "1615", ("dk.1", "2024-2025"): "1614", ("dk.1", "2025-2026"): "1613",
    ("es.2", "2021-2022"): "1361", ("es.2", "2022-2023"): "1360", ("es.2", "2023-2024"): "1359", ("es.2", "2024-2025"): "1358", ("es.2", "2025-2026"): "1357",
    ("fi.1", "2021-2022"): "1451", ("fi.1", "2022-2023"): "1450", ("fi.1", "2023-2024"): "1449", ("fi.1", "2024-2025"): "1448", ("fi.1", "2025-2026"): "1447",
    ("fr.2", "2021-2022"): "1853", ("fr.2", "2022-2023"): "1852", ("fr.2", "2023-2024"): "1851", ("fr.2", "2024-2025"): "1850", ("fr.2", "2025-2026"): "1849",
    ("it.2", "2021-2022"): "2089", ("it.2", "2022-2023"): "2088", ("it.2", "2023-2024"): "2087", ("it.2", "2024-2025"): "2086", ("it.2", "2025-2026"): "2085",
    ("nl.2", "2021-2022"): "2225", ("nl.2", "2022-2023"): "2224", ("nl.2", "2023-2024"): "2223", ("nl.2", "2024-2025"): "2222", ("nl.2", "2025-2026"): "2221",
    ("no.1", "2021-2022"): "1235", ("no.1", "2022-2023"): "1234", ("no.1", "2023-2024"): "1233", ("no.1", "2024-2025"): "1232", ("no.1", "2025-2026"): "1231",
    ("pl.1", "2021-2022"): "438", ("pl.1", "2022-2023"): "437", ("pl.1", "2023-2024"): "269", ("pl.1", "2024-2025"): "270", ("pl.1", "2025-2026"): "271",
    ("pt.2", "2021-2022"): "1698", ("pt.2", "2022-2023"): "1697", ("pt.2", "2023-2024"): "1696", ("pt.2", "2024-2025"): "1695", ("pt.2", "2025-2026"): "1694",
    ("ro.1", "2021-2022"): "833", ("ro.1", "2022-2023"): "832", ("ro.1", "2023-2024"): "1713", ("ro.1", "2024-2025"): "1712", ("ro.1", "2025-2026"): "374",
    ("sco.2", "2021-2022"): "2474", ("sco.2", "2022-2023"): "2473", ("sco.2", "2023-2024"): "2472", ("sco.2", "2024-2025"): "2471", ("sco.2", "2025-2026"): "2470",
    ("se.1", "2021-2022"): "14", ("se.1", "2022-2023"): "13", ("se.1", "2023-2024"): "12", ("se.1", "2024-2025"): "11", ("se.1", "2025-2026"): "10",
    ("sk.1", "2021-2022"): "2248", ("sk.1", "2022-2023"): "2247", ("sk.1", "2023-2024"): "2246", ("sk.1", "2024-2025"): "2245", ("sk.1", "2025-2026"): "2244",
    ("tr.2", "2021-2022"): "2206", ("tr.2", "2022-2023"): "2205", ("tr.2", "2023-2024"): "2204", ("tr.2", "2024-2025"): "2203", ("tr.2", "2025-2026"): "2202",
}
BZZOIRO_ARCHIVE_LEAGUE_IDS: dict[str, str] = {**BZZOIRO_LEAGUE_IDS,
                                              **BZZOIRO_V108_ARCHIVE_LEAGUES,
                                              **BZZOIRO_V110_LEAGUE_IDS}
BZZOIRO_ARCHIVE_SEASON_IDS: dict[tuple[str, str], str] = {
    **BZZOIRO_SEASON_IDS, **BZZOIRO_V108_ARCHIVE_SEASONS,
    **BZZOIRO_HISTORICAL_ARCHIVE_SEASONS, **BZZOIRO_V110_SEASON_IDS,
    **BZZOIRO_V110_HISTORICAL_SEASONS}

REQUIRED_COLUMNS = frozenset({
    "provider",
    "provider_match_id",
    "league_id",
    "season",
    "home_team",
    "away_team",
    "kickoff_utc",
    "status",
    "home_score",
    "away_score",
    "home_corners",
    "away_corners",
    "home_yellow_cards",
    "away_yellow_cards",
    "home_red_cards",
    "away_red_cards",
    "first_half_home_corners",
    "first_half_away_corners",
    "referee",
    "referee_id",
    "home_provider_team_id",
    "away_provider_team_id",
    "observed_at",
    "source_url",
    "source_licence",
})

_SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9._-]+$")
_SHA256_RE = re.compile(r"^[a-f0-9]{64}$")


def team_key(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def _safe_segment(value: str) -> str:
    if not value or value in {".", ".."} or not _SAFE_SEGMENT.fullmatch(value):
        raise ValueError(f"UNSAFE_ARCHIVE_SEGMENT: {value!r}")
    return value


def bzzoiro_r2_key(league: str, season: str) -> str:
    return f"{BZZOIRO_R2_PREFIX}/season={_safe_segment(season)}/league={_safe_segment(league)}/data.parquet"


def bzzoiro_manifest_r2_key(league: str, season: str) -> str:
    return f"{BZZOIRO_R2_PREFIX}/season={_safe_segment(season)}/league={_safe_segment(league)}/manifest.json"


def _aware_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _nonneg_int_pair(home: Any, away: Any) -> tuple[int, int] | None:
    if home is None or away is None:
        return None
    if isinstance(home, bool) or isinstance(away, bool):
        return None
    if not isinstance(home, int) or not isinstance(away, int):
        return None
    if home < 0 or away < 0:
        return None
    return (home, away)


def _valid_team_id(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def _valid_source_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        parsed = urlsplit(text)
    except ValueError:
        return None
    if parsed.scheme != "https" or not parsed.hostname:
        return None
    return text


def _decode_parquet_bytes(payload: bytes) -> tuple[list[str], list[dict[str, Any]]]:
    if len(payload) > MAX_BZZOIRO_PARQUET_BYTES:
        raise ValueError("BZZOIRO_PARQUET_SIZE_LIMIT")
    import pyarrow.parquet as pq

    pf = pq.ParquetFile(io.BytesIO(payload))
    if pf.metadata.num_rows > MAX_BZZOIRO_ROWS:
        raise ValueError("BZZOIRO_PARQUET_ROW_LIMIT")
    table = pf.read()
    return list(table.column_names), table.to_pylist()


def normalize_bzzoiro_row(raw: dict[str, Any], *, league: str, season: str) -> dict[str, Any] | None:
    """Normalize and strictly validate a single Bzzoiro Parquet row."""
    if raw.get("provider") != "bzzoiro":
        return None
    expected_league = BZZOIRO_LEAGUE_IDS.get(league)
    expected_season = BZZOIRO_SEASON_IDS.get((league, season))
    if expected_league is None or expected_season is None:
        return None
    if str(raw.get("league_id") or "").strip() != expected_league:
        return None
    if str(raw.get("season") or "").strip() != expected_season:
        return None

    status = str(raw.get("status") or "").strip().upper()
    if status not in ALLOWED_STATUSES:
        return None

    score = _nonneg_int_pair(raw.get("home_score"), raw.get("away_score"))
    if score is None:
        return None

    licence = raw.get("source_licence")
    if licence not in ALLOWED_LICENCES:
        return None
    source_url = _valid_source_url(raw.get("source_url"))
    if source_url is None:
        return None

    match_id = str(raw.get("provider_match_id") or "").strip()
    if not match_id:
        return None

    home_id = _valid_team_id(raw.get("home_provider_team_id"))
    away_id = _valid_team_id(raw.get("away_provider_team_id"))
    if home_id is None or away_id is None or home_id == away_id:
        return None

    kickoff = _aware_dt(raw.get("kickoff_utc"))
    if kickoff is None:
        return None
    home_team = (raw.get("home_team") or "").strip()
    away_team = (raw.get("away_team") or "").strip()
    if not home_team or not away_team or team_key(home_team) == team_key(away_team):
        return None

    local_day = kickoff.astimezone(ISTANBUL).date().isoformat()
    corners = _nonneg_int_pair(raw.get("home_corners"), raw.get("away_corners"))
    first_half_corners = _nonneg_int_pair(
        raw.get("first_half_home_corners"), raw.get("first_half_away_corners")
    )
    yellow_cards = _nonneg_int_pair(raw.get("home_yellow_cards"), raw.get("away_yellow_cards"))
    red_cards = _nonneg_int_pair(raw.get("home_red_cards"), raw.get("away_red_cards"))

    observed = _aware_dt(raw.get("observed_at"))
    tech_observed = _aware_dt(raw.get("statistics_cache_observed_at")) or observed

    return {
        "id": f"bzzoiro:{match_id}",
        "provider": "bzzoiro",
        "provider_match_id": match_id,
        "league": league,
        "season": season,
        "date": local_day,
        "kickoff_utc": kickoff,
        "status": status,
        "home_team": home_team,
        "away_team": away_team,
        "home_provider_team_id": home_id,
        "away_provider_team_id": away_id,
        "regulation": score,
        "half_time": None,
        "corners": corners,
        "first_half_corners": first_half_corners,
        "yellow_cards": yellow_cards,
        "red_cards": red_cards,
        "referee": raw.get("referee"),
        "referee_id": raw.get("referee_id"),
        "observed_at": observed,
        "technical_observed_at": tech_observed,
        "source_url": source_url,
        "source_licence": licence,
        "competition_scope": "domestic",
    }


@dataclass
class BzzoiroReadResult:
    rows: list[dict[str, Any]] = field(default_factory=list)
    quarantined: list[dict[str, Any]] = field(default_factory=list)
    provider_team_ids: dict[str, set[int]] = field(default_factory=dict)
    sha256: str | None = None
    size_bytes: int = 0
    row_count: int = 0


def read_bzzoiro_payload(
    payload: bytes,
    *,
    league: str,
    season: str,
    expected_sha256: str | None = None,
    expected_size_bytes: int | None = None,
    expected_row_count: int | None = None,
) -> BzzoiroReadResult:
    """Validate checksum, size, schema, licence, and permanently quarantine conflicts."""
    if expected_size_bytes is not None and len(payload) != expected_size_bytes:
        raise ValueError("BZZOIRO_SIZE_MISMATCH")
    actual_sha = hashlib.sha256(payload).hexdigest()
    if expected_sha256 is not None and actual_sha != expected_sha256:
        raise ValueError("BZZOIRO_SHA256_MISMATCH")

    cols, raw_rows = _decode_parquet_bytes(payload)
    missing_cols = REQUIRED_COLUMNS - set(cols)
    if missing_cols:
        raise ValueError(f"BZZOIRO_SCHEMA_MISSING_COLUMNS: {sorted(missing_cols)}")
    if expected_row_count is not None and len(raw_rows) != expected_row_count:
        raise ValueError("BZZOIRO_ROW_COUNT_MISMATCH")

    result = BzzoiroReadResult(sha256=actual_sha, size_bytes=len(payload), row_count=len(raw_rows))
    seen_ids: dict[str, tuple[str, str, str]] = {}
    by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
    quarantined_keys: set[tuple[str, str, str]] = set()
    quarantined_ids: set[str] = set()

    for raw in raw_rows:
        norm = normalize_bzzoiro_row(raw, league=league, season=season)
        if norm is None:
            result.quarantined.append({"reason": "INVALID_OR_UNLICENSED_ROW", "provider_match_id": raw.get("provider_match_id")})
            continue
        key = (norm["date"], team_key(norm["home_team"]), team_key(norm["away_team"]))
        mid = norm["id"]

        if key in quarantined_keys or mid in quarantined_ids:
            result.quarantined.append({"reason": "PERMANENTLY_QUARANTINED", "id": mid, "key": key})
            continue

        prev_key = seen_ids.get(mid)
        if prev_key is not None and prev_key != key:
            quarantined_ids.add(mid)
            quarantined_keys.add(prev_key)
            quarantined_keys.add(key)
            by_key.pop(prev_key, None)
            result.quarantined.append({"reason": "MATCH_ID_CONFLICT", "id": mid, "key": key})
            continue
        seen_ids[mid] = key

        existing = by_key.get(key)
        if existing is not None:
            if existing["regulation"] != norm["regulation"]:
                quarantined_keys.add(key)
                quarantined_ids.add(existing["id"])
                quarantined_ids.add(mid)
                by_key.pop(key, None)
                result.quarantined.append({
                    "reason": "SCORE_CONFLICT",
                    "existing_id": existing["id"],
                    "conflicting_id": mid,
                    "key": key,
                })
            continue
        by_key[key] = norm

    for row in by_key.values():
        for side_name, side_id in (
            (row["home_team"], row["home_provider_team_id"]),
            (row["away_team"], row["away_provider_team_id"]),
        ):
            result.provider_team_ids.setdefault(team_key(side_name), set()).add(side_id)

    result.rows = sorted(by_key.values(), key=lambda r: (r["date"], r["id"]))
    return result


def read_local_bzzoiro_archive(
    base_dir: Path,
    league: str,
    season: str,
    *,
    respect_license_block: bool = False,
) -> BzzoiroReadResult:
    """Read and verify a local Bzzoiro Parquet partition (read-only)."""
    if respect_license_block and source_block(league, season) == "BLOCKED_SOURCE_LICENSE":
        raise ValueError("BLOCKED_SOURCE_LICENSE")
    path = base_dir / f"season={_safe_segment(season)}" / f"league={_safe_segment(league)}" / "data.parquet"
    if not path.exists():
        return BzzoiroReadResult()
    return read_bzzoiro_payload(path.read_bytes(), league=league, season=season)


def read_r2_bzzoiro_archive(store: Any, league: str, season: str) -> BzzoiroReadResult:
    """Read and manifest-verify an immutable Bzzoiro Parquet partition from R2."""
    if source_block(league, season) == "BLOCKED_SOURCE_LICENSE":
        raise ValueError("BLOCKED_SOURCE_LICENSE")
    manifest_key = bzzoiro_manifest_r2_key(league, season)
    manifest_bytes = store.get_object(manifest_key)
    manifest = json.loads(manifest_bytes)
    if (manifest.get("provider") != "bzzoiro"
            or manifest.get("league") != league
            or manifest.get("season") != season
            or manifest.get("policy") != BZZOIRO_POLICY_VERSION):
        raise ValueError("BZZOIRO_MANIFEST_SCOPE_MISMATCH")
    data_key = manifest.get("key")
    if data_key != bzzoiro_r2_key(league, season):
        raise ValueError("BZZOIRO_MANIFEST_KEY_MISMATCH")

    sha = manifest.get("sha256")
    size_bytes = manifest.get("size_bytes")
    row_count = manifest.get("row_count")
    if not isinstance(sha, str) or not _SHA256_RE.fullmatch(sha):
        raise ValueError("BZZOIRO_MANIFEST_SHA256_REQUIRED")
    if isinstance(size_bytes, bool) or not isinstance(size_bytes, int) or size_bytes <= 0:
        raise ValueError("BZZOIRO_MANIFEST_SIZE_REQUIRED")
    if isinstance(row_count, bool) or not isinstance(row_count, int) or row_count <= 0:
        raise ValueError("BZZOIRO_MANIFEST_ROW_COUNT_REQUIRED")

    payload = store.get_object(data_key)
    return read_bzzoiro_payload(
        payload,
        league=league,
        season=season,
        expected_sha256=sha,
        expected_size_bytes=size_bytes,
        expected_row_count=row_count,
    )
