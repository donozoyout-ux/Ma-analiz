"""Verified R2 rows and observation times for downstream analysis consumers."""
from pathlib import Path
import re

from app.api.european_league_r2 import observed_at, read_season
from app.archive.bzzoiro_reader import read_local_bzzoiro_archive, read_r2_bzzoiro_archive, team_key
from app.jobs.archive_inventory import match_key, merge_archives, read_legacy
from app.jobs.european_league_r2 import source_for

_AFFILIATION_TOKENS = re.compile(r"\b(?:fc|cf|sc|sv|ac|as|ssc|rcd|rc|ud|cd|sd|bk|fk|sk|if|ik|1\.)\b")


def canonical_team_alias(name: str) -> str:
    """Strip common club prefixes/suffixes only for cross-provider fixture matching."""
    cleaned = _AFFILIATION_TOKENS.sub(" ", team_key(name))
    return " ".join(cleaned.split()) or team_key(name)


def merge_with_bzzoiro(base_rows: list[dict], bzzoiro_rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """Merge OpenFootball/lifecycle rows with Bzzoiro rows, quarantining score conflicts.

    Returns ``(merged_rows, quarantined)``. Missing technical values stay ``None``.
    """
    quarantined: list[dict] = []
    by_exact: dict[tuple[str, str, str], dict] = {}
    by_alias: dict[tuple[str, str, str], tuple[str, str, str]] = {}

    for row in base_rows:
        exact = (row["date"], team_key(row["home_team"]), team_key(row["away_team"]))
        alias = (row["date"], canonical_team_alias(row["home_team"]), canonical_team_alias(row["away_team"]))
        by_exact[exact] = dict(row)
        by_alias[alias] = exact

    for bzz in bzzoiro_rows:
        exact = (bzz["date"], team_key(bzz["home_team"]), team_key(bzz["away_team"]))
        alias = (bzz["date"], canonical_team_alias(bzz["home_team"]), canonical_team_alias(bzz["away_team"]))
        target_key = exact if exact in by_exact else by_alias.get(alias)
        if target_key is None:
            by_exact[exact] = dict(bzz)
            by_alias[alias] = exact
            continue

        existing = by_exact[target_key]
        existing_score = tuple(existing["regulation"]) if existing.get("regulation") is not None else None
        bzz_score = tuple(bzz["regulation"]) if bzz.get("regulation") is not None else None
        if existing_score is not None and bzz_score is not None and existing_score != bzz_score:
            quarantined.append({
                "reason": "CROSS_SOURCE_SCORE_CONFLICT",
                "date": bzz["date"],
                "home_team": existing["home_team"],
                "away_team": existing["away_team"],
                "existing_score": existing_score,
                "bzzoiro_score": bzz_score,
            })
            by_exact.pop(target_key, None)
            by_alias.pop(alias, None)
            continue

        # Compatible match: enrich missing technical & provider ID fields without fabricating observed_at.
        merged = dict(existing)
        if merged.get("regulation") is None and bzz_score is not None:
            merged["regulation"] = bzz["regulation"]
        for field in (
            "corners", "first_half_corners", "yellow_cards", "red_cards",
            "referee", "referee_id", "home_provider_team_id", "away_provider_team_id",
            "kickoff_utc", "competition_scope",
        ):
            if merged.get(field) is None and bzz.get(field) is not None:
                merged[field] = bzz[field]
        by_exact[target_key] = merged

    merged_rows = sorted(by_exact.values(), key=lambda row: (row["date"], row["id"]))
    return merged_rows, quarantined


def read_combined_archive(
    store,
    league: str,
    season: str,
    *,
    bzzoiro_local_dir: Path | None = None,
    include_bzzoiro_r2: bool = True,
) -> tuple[list[dict], list[dict]]:
    """Read OpenFootball/lifecycle archive and enrich with Bzzoiro if available."""
    base_rows = read_analysis_archive(store, league, season)
    bzz_rows: list[dict] = []
    quarantined: list[dict] = []
    if include_bzzoiro_r2 and store is not None:
        try:
            res = read_r2_bzzoiro_archive(store, league, season)
            bzz_rows.extend(res.rows)
            quarantined.extend(res.quarantined)
        except Exception:
            pass
    if not bzz_rows and bzzoiro_local_dir is not None:
        res = read_local_bzzoiro_archive(bzzoiro_local_dir, league, season)
        bzz_rows.extend(res.rows)
        quarantined.extend(res.quarantined)
    merged, cross_quarantined = merge_with_bzzoiro(base_rows, bzz_rows)
    return merged, [*quarantined, *cross_quarantined]


class LegacyEvidence:
    """Keep the same immutable receipt used by the production readers."""

    def __init__(self, store):
        self.store = store
        self.heads = {}

    def list_objects(self, prefix):
        return self.store.list_objects(prefix)

    def head_object(self, key):
        if key not in self.heads:
            self.heads[key] = self.store.head_object(key)
        return self.heads[key]

    def get_object(self, key):
        info = self.head_object(key)
        if info is None:
            raise ValueError("LEGACY_OBJECT_MISSING")
        body = self.store.get_object(key)
        if len(body) != info.size:
            raise ValueError("LEGACY_OBJECT_SIZE_CHANGED")
        return body


def read_legacy_history(store, league, season):
    proof = LegacyEvidence(store)
    rows = read_legacy(proof, league, season)
    stamp = observed_at(*proof.heads.values())
    return [{**row, "observed_at": stamp} for row in rows]


def read_analysis_archive(store, league, season, *, expected_raw_sha=None, before=None):
    source = source_for(league, season)
    legacy = read_legacy_history(store, league, season)
    daily = read_season(store, source, expected_raw_sha=expected_raw_sha, with_observation=True, before=before)
    if before is not None:
        legacy = [row for row in legacy if row["date"] < before.isoformat()]
    rows = merge_archives(legacy, daily)
    ids = {row["id"] for row in rows}
    if len(ids) != len(rows) or any(row["league"] != league or row["season"] != season for row in rows):
        raise ValueError("ANALYSIS_MATCH_SCOPE_OR_ID_CONFLICT")
    return sorted(rows, key=lambda row: (match_key(row), row["id"]))
