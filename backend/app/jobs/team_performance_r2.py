"""Read-only team performance statistics from verified R2 archives.

Computes W/D/L, goals, home/away splits, form and clean-sheet metrics
from immutable R2 Parquet archives. Only matches with source FT scores
(regulation != null) are included. Future fixtures (FIXTURE_ONLY) are
never counted as completed matches. Missing data is never fabricated.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from botocore.config import Config

from app.analysis.archive_readback import read_analysis_archive
from app.analysis.r2_match_analysis import ISTANBUL, team_key
from app.jobs.european_league_r2 import BUCKET, LEAGUES, SEASONS, source_block
from app.storage.r2 import ObjectStore, R2ObjectStore


class TeamPerformanceBlocked(ValueError):
    pass


def _empty_stats(team: str, league: str, season: str, reason: str) -> dict[str, Any]:
    return {
        "team": team,
        "league_id": league,
        "season": season,
        "source": "R2",
        "data_scope": "R2_VERIFIED_ARCHIVE_ONLY",
        "played": 0,
        "wins": 0,
        "draws": 0,
        "losses": 0,
        "goals_for": 0,
        "goals_against": 0,
        "goal_difference": 0,
        "goals_per_match": None,
        "goals_against_per_match": None,
        "unscored_fixtures": 0,
        "past_unscored_fixtures": 0,
        "future_fixtures": 0,
        "clean_sheets": 0,
        "clean_sheet_rate": None,
        "home_played": 0,
        "home_wins": 0,
        "home_goals_for": 0,
        "home_goals_against": 0,
        "away_played": 0,
        "away_wins": 0,
        "away_goals_for": 0,
        "away_goals_against": 0,
        "form_5": [],
        "form_10": [],
        "matches_analyzed": 0,
        "warnings": [reason],
        "operation": f"TEAM_PERFORMANCE_R2_READ_ONLY:{league}:{season}",
    }


def compute_team_stats(team: str, *, league: str, season: str,
                       store: Optional[ObjectStore] = None) -> dict[str, Any]:
    """Read-only team performance from verified R2 archives.

    Supports Bundesliga (de.bl1), Premier League (en.pl), La Liga (es.1)
    and Turkish Süper Lig (tr.1).
    Seasons: 2024-2025, 2025-2026, 2026-2027, 2027-2028.
    Turkish Süper Lig supports 2024-2025 and 2025-2026 only.

    Never creates an SQL engine or writes. Only matches with source FT
    scores (regulation != null) are included. Future fixtures are never
    counted as completed.

    `store` is optional for testing; when omitted a live R2ObjectStore is used.

    Returns empty stats (with a warning) when no source scores exist for the
    team, rather than raising. Raises TeamPerformanceBlocked for invalid
    input and lets R2 read errors propagate as ValueError so callers can
    distinguish read errors from genuinely empty data.
    """
    if not isinstance(team, str) or not team.strip() or len(team) > 150:
        raise TeamPerformanceBlocked("INVALID_TEAM")
    team = team.strip()
    if league not in LEAGUES:
        raise TeamPerformanceBlocked("UNSUPPORTED_LEAGUE")
    if season not in SEASONS:
        raise TeamPerformanceBlocked("UNSUPPORTED_SEASON")
    if blocked := source_block(league, season):
        return _empty_stats(team, league, season, blocked)

    owned = store is None
    if owned:
        store = R2ObjectStore(client_config=Config(
            connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 1}))
    try:
        if store.bucket != BUCKET:
            raise ValueError("UNEXPECTED_R2_BUCKET")
        rows = read_analysis_archive(store, league, season)
    finally:
        if owned:
            store.client.close()

    key = team_key(team)
    today = datetime.now(ISTANBUL).date().isoformat()
    eligible, fixtures_only, unscored, future = [], 0, 0, 0
    for row in rows:
        home = team_key(row["home_team"]) == key
        if not home and team_key(row["away_team"]) != key:
            continue
        regulation = row["regulation"]
        if row["date"] > today:
            future += 1
        elif regulation is None:
            unscored += 1
        elif (not isinstance(regulation, (list, tuple)) or len(regulation) != 2
              or any(type(v) is not int or v < 0 for v in regulation)):
            raise ValueError("INVALID_ARCHIVE_SCORE")
        else:
            eligible.append((row, home, regulation))
        fixtures_only += regulation is None
    # Sort by date descending for form (newest first)
    eligible.sort(key=lambda pair: pair[0].get("date", ""), reverse=True)

    stats = dict(
        team=team, league_id=league, season=season, source="R2",
        data_scope="R2_VERIFIED_ARCHIVE_ONLY",
        played=0, wins=0, draws=0, losses=0,
        goals_for=0, goals_against=0, goal_difference=0,
        goals_per_match=None, goals_against_per_match=None,
        unscored_fixtures=fixtures_only, past_unscored_fixtures=unscored, future_fixtures=future,
        clean_sheets=0, clean_sheet_rate=None,
        home_played=0, home_wins=0, home_goals_for=0, home_goals_against=0,
        away_played=0, away_wins=0, away_goals_for=0, away_goals_against=0,
        form_5=[], form_10=[],
        matches_analyzed=0,
        warnings=[],
        operation=f"TEAM_PERFORMANCE_R2_READ_ONLY:{league}:{season}",
    )

    form_entries = []
    for row, home, regulation in eligible:
        gf, ga = ((regulation[0], regulation[1]) if home
                  else (regulation[1], regulation[0]))
        outcome = "W" if gf > ga else ("D" if gf == ga else "L")
        stats["played"] += 1
        stats[{"W": "wins", "D": "draws", "L": "losses"}[outcome]] += 1
        stats["goals_for"] += gf
        stats["goals_against"] += ga
        key = "home" if home else "away"
        stats[f"{key}_played"] += 1
        stats[f"{key}_goals_for"] += gf
        stats[f"{key}_goals_against"] += ga
        if outcome == "W":
            stats[f"{key}_wins"] += 1
        if ga == 0:
            stats["clean_sheets"] += 1
        if len(form_entries) < 10:
            form_entries.append(outcome)

    stats["goal_difference"] = stats["goals_for"] - stats["goals_against"]
    stats["form_5"] = form_entries[:5]
    stats["form_10"] = form_entries[:10]
    stats["matches_analyzed"] = stats["played"]

    if stats["played"] > 0:
        stats["goals_per_match"] = stats["goals_for"] / stats["played"]
        stats["goals_against_per_match"] = stats["goals_against"] / stats["played"]
        stats["clean_sheet_rate"] = stats["clean_sheets"] / stats["played"]
    else:
        stats["warnings"].append("NO_SOURCE_SCORES_IN_ARCHIVE")

    if unscored:
        stats["warnings"].append("PAST_FIXTURES_WITHOUT_SCORE")
    return stats
