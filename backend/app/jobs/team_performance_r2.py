"""Read-only team performance statistics from verified R2 archives.

Computes W/D/L, goals, home/away splits, form and clean-sheet metrics
from immutable R2 Parquet archives. Only matches with source FT scores
(regulation != null) are included. Future fixtures (FIXTURE_ONLY) are
never counted as completed matches. Missing data is never fabricated.
"""
from __future__ import annotations

from typing import Any, Optional, Callable

from app.storage.r2 import ObjectStore, R2ObjectStore

SUPPORTED_SEASONS = ["2024-2025", "2025-2026", "2026-2027", "2027-2028"]
TR_SEASONS = ["2024-2025", "2025-2026"]

# League -> R2 archive reader callable. Readers are resolved lazily at call
# time so monkeypatching in tests takes effect. Signatures:
#   de.bl1: read_bundesliga_season(store, season)          -> 2 args
#   es.1/en.pl: read_season(store, league, season)         -> 3 args
#   tr.1: read_turkish_season(store, season)               -> 2 args
#   fr.1/it.1/be.1: no verified R2 archive -> empty stats
LEAGUE_READERS: dict[str, str] = {
    "de.bl1": "bundlesliga_r2_archive",
    "es.1": "es_en_r2_archive",
    "en.pl": "es_en_r2_archive",
    "tr.1": "tr_r2_archive",
    "fr.1": "no_archive",
    "it.1": "no_archive",
    "be.1": "no_archive",
}


class TeamPerformanceBlocked(ValueError):
    pass


def validate_league(league: str) -> str:
    if league not in LEAGUE_READERS:
        raise TeamPerformanceBlocked(f"UNSUPPORTED_LEAGUE:{league}")
    return league


def validate_season(league: str, season: str) -> str:
    if season not in SUPPORTED_SEASONS:
        raise TeamPerformanceBlocked(f"UNSUPPORTED_SEASON:{season}")
    if league == "tr.1" and season not in TR_SEASONS:
        raise TeamPerformanceBlocked(f"UNSUPPORTED_TR_SEASON:{season}")
    return season


def _get_reader(league: str) -> Callable:
    """Look up the R2 archive reader for a league at call time.

    Returns a callable with signature (store, league, season) -> list[dict].
    Readers with a 2-arg native signature (bundesliga, turkish) are wrapped.
    Using module attribute access (not import-time binding) so that
    monkeypatching in tests takes effect.
    """
    if league == "de.bl1":
        import app.api.bundesliga_r2_archive as api
        def _reader(store, league, season):
            return api.read_bundesliga_season(store, season)
        return _reader
    if league in ("es.1", "en.pl"):
        import app.api.es_en_r2_archive as api
        return api.read_season
    if league == "tr.1":
        import app.api.tr_r2_archive as api
        def _reader(store, league, season):
            return api.read_turkish_season(store, season)
        return _reader
    if league in ("fr.1", "it.1", "be.1"):
        def _reader(store, league, season):
            return []  # No verified R2 archive for these leagues
        return _reader
    raise TeamPerformanceBlocked(f"UNSUPPORTED_LEAGUE:{league}")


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
    validate_league(league)
    validate_season(league, season)

    if store is None:
        store = R2ObjectStore()

    try:
        if store.bucket != "sdfgdsgdg":
            raise ValueError("UNEXPECTED_R2_BUCKET")
        reader = _get_reader(league)
        rows = reader(store, league, season)
    except ValueError:
        # R2 read error (missing objects, checksum mismatch, etc.) — let it
        # propagate so callers can distinguish from empty data.
        raise
    except Exception as exc:
        raise ValueError(f"R2_READ_ERROR:{exc}") from exc

    team_lower = team.casefold()
    eligible = []
    for row in rows:
        if row.get("league") != league or row.get("season") != season:
            continue
        home = row.get("home_team", "").casefold() == team_lower
        away = row.get("away_team", "").casefold() == team_lower
        if not home and not away:
            continue
        regulation = row.get("regulation")
        if not isinstance(regulation, list) or len(regulation) != 2:
            continue  # No source FT score — fixture only, not completed
        if any(type(v) is not int or v < 0 for v in regulation):
            continue  # Invalid score — skip, never fabricate
        eligible.append((row, home, regulation))

    # Sort by date descending for form (newest first)
    eligible.sort(key=lambda pair: pair[0].get("date", ""), reverse=True)

    stats = dict(
        team=team, league_id=league, season=season, source="R2",
        data_scope="R2_VERIFIED_ARCHIVE_ONLY",
        played=0, wins=0, draws=0, losses=0,
        goals_for=0, goals_against=0, goal_difference=0,
        goals_per_match=None,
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
        stats["clean_sheet_rate"] = stats["clean_sheets"] / stats["played"]
    else:
        stats["warnings"].append("NO_SOURCE_SCORES_IN_ARCHIVE")

    return stats
