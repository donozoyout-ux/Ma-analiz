"""Read-only Bzzoiro Parquet archive adapter with SHA-256, licence, and quarantine checks.

Supports both:
- Immutable R2 prefix: ``bzzoiro/archive/season=<season>/league=<league>/``
- Local bulk directory: ``backend/data/bzzoiro_bulk/archive/season=<season>/league=<league>/data.parquet``

Missing values remain ``None`` (never coerced to 0). Conflicting scores are
quarantined rather than silently overwritten or crashing the whole season.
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
from zoneinfo import ZoneInfo


def team_key(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())

ISTANBUL = ZoneInfo("Europe/Istanbul")
BZZOIRO_R2_PREFIX = "bzzoiro/archive"
BZZOIRO_POLICY_VERSION = "Bzzoiro API Data Usage and License v4.0"
ALLOWED_LICENCES = {"bzzoiro", BZZOIRO_POLICY_VERSION}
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


def _decode_parquet_bytes(payload: bytes) -> tuple[list[str], list[dict[str, Any]]]:
    import pyarrow.parquet as pq

    table = pq.ParquetFile(io.BytesIO(payload)).read()
    return list(table.column_names), table.to_pylist()


def normalize_bzzoiro_row(raw: dict[str, Any], *, league: str, season: str) -> dict[str, Any] | None:
    """Normalize a single Bzzoiro Parquet row into the canonical analysis row shape."""
    if raw.get("provider") != "bzzoiro":
        return None
    licence = raw.get("source_licence")
    if licence not in ALLOWED_LICENCES:
        return None
    kickoff = _aware_dt(raw.get("kickoff_utc"))
    if kickoff is None:
        return None
    home_team = (raw.get("home_team") or "").strip()
    away_team = (raw.get("away_team") or "").strip()
    if not home_team or not away_team:
        return None
    match_id = str(raw.get("provider_match_id") or "").strip()
    if not match_id:
        return None

    local_day = kickoff.astimezone(ISTANBUL).date().isoformat()
    score = _nonneg_int_pair(raw.get("home_score"), raw.get("away_score"))
    corners = _nonneg_int_pair(raw.get("home_corners"), raw.get("away_corners"))
    first_half_corners = _nonneg_int_pair(
        raw.get("first_half_home_corners"), raw.get("first_half_away_corners")
    )
    yellow_cards = _nonneg_int_pair(raw.get("home_yellow_cards"), raw.get("away_yellow_cards"))
    red_cards = _nonneg_int_pair(raw.get("home_red_cards"), raw.get("away_red_cards"))

    observed = _aware_dt(raw.get("observed_at"))
    return {
        "id": f"bzzoiro:{match_id}",
        "provider": "bzzoiro",
        "provider_match_id": match_id,
        "league": league,
        "season": season,
        "date": local_day,
        "kickoff_utc": kickoff,
        "status": str(raw.get("status") or "").upper(),
        "home_team": home_team,
        "away_team": away_team,
        "home_provider_team_id": raw.get("home_provider_team_id"),
        "away_provider_team_id": raw.get("away_provider_team_id"),
        "regulation": score,
        "half_time": None,
        "corners": corners,
        "first_half_corners": first_half_corners,
        "yellow_cards": yellow_cards,
        "red_cards": red_cards,
        "referee": raw.get("referee"),
        "referee_id": raw.get("referee_id"),
        "observed_at": observed,
        "source_url": raw.get("source_url"),
        "source_licence": licence,
        "competition_scope": "domestic",
    }


@dataclass
class BzzoiroReadResult:
    rows: list[dict[str, Any]] = field(default_factory=list)
    quarantined: list[dict[str, Any]] = field(default_factory=list)
    provider_team_ids: dict[str, set[int]] = field(default_factory=dict)
    sha256: str | None = None
    row_count: int = 0


def read_bzzoiro_payload(
    payload: bytes,
    *,
    league: str,
    season: str,
    expected_sha256: str | None = None,
    expected_row_count: int | None = None,
) -> BzzoiroReadResult:
    """Validate checksum, schema, licence, and normalize rows from Parquet bytes."""
    actual_sha = hashlib.sha256(payload).hexdigest()
    if expected_sha256 is not None and actual_sha != expected_sha256:
        raise ValueError("BZZOIRO_SHA256_MISMATCH")

    cols, raw_rows = _decode_parquet_bytes(payload)
    missing_cols = REQUIRED_COLUMNS - set(cols)
    if missing_cols:
        raise ValueError(f"BZZOIRO_SCHEMA_MISSING_COLUMNS: {sorted(missing_cols)}")
    if expected_row_count is not None and len(raw_rows) != expected_row_count:
        raise ValueError("BZZOIRO_ROW_COUNT_MISMATCH")

    result = BzzoiroReadResult(sha256=actual_sha, row_count=len(raw_rows))
    seen_ids: dict[str, tuple[str, str, str]] = {}
    by_key: dict[tuple[str, str, str], dict[str, Any]] = {}

    for raw in raw_rows:
        norm = normalize_bzzoiro_row(raw, league=league, season=season)
        if norm is None:
            result.quarantined.append({"reason": "INVALID_OR_UNLICENSED_ROW", "raw": raw})
            continue
        key = (norm["date"], team_key(norm["home_team"]), team_key(norm["away_team"]))
        prev_key = seen_ids.get(norm["id"])
        if prev_key is not None and prev_key != key:
            result.quarantined.append({"reason": "MATCH_ID_CONFLICT", "row": norm})
            continue
        seen_ids[norm["id"]] = key

        existing = by_key.get(key)
        if existing is not None:
            if existing["regulation"] != norm["regulation"]:
                result.quarantined.append({
                    "reason": "SCORE_CONFLICT",
                    "existing_id": existing["id"],
                    "conflicting_id": norm["id"],
                    "key": key,
                })
                by_key.pop(key, None)
                continue
            # Duplicate identical match: keep first, enrich missing technical fields if any
            continue
        by_key[key] = norm

        for side_name, side_id in (
            (norm["home_team"], norm["home_provider_team_id"]),
            (norm["away_team"], norm["away_provider_team_id"]),
        ):
            if isinstance(side_id, int) and not isinstance(side_id, bool):
                result.provider_team_ids.setdefault(team_key(side_name), set()).add(side_id)

    result.rows = sorted(by_key.values(), key=lambda r: (r["date"], r["id"]))
    return result


def read_local_bzzoiro_archive(
    base_dir: Path,
    league: str,
    season: str,
) -> BzzoiroReadResult:
    """Read and verify a local Bzzoiro Parquet partition (read-only)."""
    path = base_dir / f"season={_safe_segment(season)}" / f"league={_safe_segment(league)}" / "data.parquet"
    if not path.exists():
        return BzzoiroReadResult()
    return read_bzzoiro_payload(path.read_bytes(), league=league, season=season)


def read_r2_bzzoiro_archive(store: Any, league: str, season: str) -> BzzoiroReadResult:
    """Read and manifest-verify an immutable Bzzoiro Parquet partition from R2."""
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
    payload = store.get_object(data_key)
    return read_bzzoiro_payload(
        payload,
        league=league,
        season=season,
        expected_sha256=manifest.get("sha256"),
        expected_row_count=manifest.get("row_count"),
    )


def build_team_alias_index(rows: list[dict[str, Any]]) -> dict[str, set[int]]:
    """Build a mapping from normalized team name -> verified Bzzoiro provider_team_id(s)."""
    index: dict[str, set[int]] = {}
    for row in rows:
        for name_field, id_field in (
            ("home_team", "home_provider_team_id"),
            ("away_team", "away_provider_team_id"),
        ):
            name = row.get(name_field)
            pid = row.get(id_field)
            if name and isinstance(pid, int) and not isinstance(pid, bool):
                index.setdefault(team_key(name), set()).add(pid)
    return index
