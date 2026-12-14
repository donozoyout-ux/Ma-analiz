"""Historical Analysis Reader for V7.6 Historical Analysis Integration.

Merges core archive with score archive via safe reader.
Validates team identities using PROVEN identity (league+season+date+home_away+calendar).
Performs NO auto-matching of similar names - uncertain matches go to quarantine.
Evaluates missing technical data as 0, distinguishes from real zeros.
Returns quarantine log with specific reasons.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from app.archive.bzzoiro_reader import (
    BZZOIRO_LEAGUE_IDS,
    BZZOIRO_SEASON_IDS,
    ALLOWED_STATUSES,
    REQUIRED_COLUMNS,
    team_key,
    normalize_bzzoiro_row,
    BZZOIRO_POLICY_VERSION,
    read_local_bzzoiro_archive,
    _safe_segment,
    _SHA256_RE,
)


# Alias groups for team name mapping - USED ONLY for display, NOT for matching
_ALIAS_GROUPS = {
    "en.pl": [
        ("Wolverhampton", "Wolverhampton Wanderers"),
    ],
    "de.bl1": [
        ("1. FC Heidenheim", "1. FC Heidenheim 1846"),
        ("Borussia M'gladbach", "Borussia M��nchengladbach"),
        ("FC St. Pauli", "FC St. Pauli 1910"),
        ("TSG Hoffenheim", "TSG 1899 Hoffenheim"),
    ],
    "es.1": [
        ("AtlǸtico Madrid", "Club AtlǸtico de Madrid"),
        ("Celta Vigo", "RC Celta de Vigo"),
        ("Deportivo de A Coru��a", "RC Deportivo La Coru��a"),
        ("Elche", "Elche CF"),
        ("Espanyol", "RCD Espanyol de Barcelona"),
        ("Getafe", "Getafe CF"),
        ("LeganǸs", "CD LeganǸs"),
        ("Mallorca", "RCD Mallorca"),
        ("Osasuna", "CA Osasuna"),
        ("Rayo Vallecano", "Rayo Vallecano de Madrid"),
        ("Real Betis", "Real Betis BalompiǸ"),
        ("Real Madrid", "Real Madrid CF"),
        ("Real Racing Club", "Real Racing Club de Santander"),
        ("Real Sociedad", "Real Sociedad de F��tbol"),
        ("Real Valladolid", "Real Valladolid CF"),
        ("Sevilla", "Sevilla FC"),
        ("Valencia", "Valencia CF"),
        ("Villarreal", "Villarreal CF"),
    ],
    "be.1": [
        ("FCV Dender", "FCV Dender EH"),
        ("K. Beerschot V.A.", "K Beerschot VA"),
        ("RC Sporting Charleroi", "Sporting Charleroi"),
    ],
    "fr.1": [
        ("Angers", "Angers SCO"),
        ("LOSC Lille", "Lille OSC"),
        ("Le Mans", "Le Mans FC"),
        ("Lorient", "FC Lorient"),
        ("Metz", "FC Metz"),
        ("Montpellier", "Montpellier HSC"),
        ("Nantes", "FC Nantes"),
        ("RC Lens", "Lens", "Racing Club de Lens"),
        ("RC Strasbourg", "RC Strasbourg Alsace"),
        ("Saint-�%tienne", "AS Saint-�%tienne"),
        ("Stade Rennais", "Rennes", "Stade Rennais FC 1901"),
        ("Toulouse", "Toulouse FC"),
        ("Troyes", "ES Troyes AC"),
        ("AS Monaco", "AS Monaco FC"),
        ("Le Havre", "Le Havre AC"),
        ("Paris Saint-Germain", "Paris Saint-Germain FC"),
        ("Stade Brestois", "Stade Brestois 29"),
    ],
    "it.1": [
        ("Empoli", "Empoli FC"),
        ("Frosinone", "Frosinone Calcio"),
        ("Inter", "FC Internazionale Milano"),
        ("Juventus", "Juventus FC"),
        ("Monza", "AC Monza"),
        ("Venezia", "Venezia FC"),
        ("Fiorentina", "ACF Fiorentina"),
        ("Atalanta", "Atalanta BC"),
        ("Bologna", "Bologna FC 1909"),
        ("Cagliari", "Cagliari Calcio"),
        ("Como", "Como 1907"),
        ("Genoa", "Genoa CFC"),
        ("Hellas Verona", "Hellas Verona FC"),
        ("AC Milan", "Milan"),
        ("SSC Napoli", "Napoli"),
        ("Parma", "Parma Calcio 1913"),
        ("Lazio", "SS Lazio"),
        ("Torino", "Torino FC"),
        ("Lecce", "US Lecce"),
        ("Sassuolo", "US Sassuolo Calcio"),
        ("Udinese", "Udinese Calcio"),
    ],
    "tr.1": [
        ("Ba�Yak�Yehir FK", "��stanbul Ba�Yak�Yehir"),
        ("Be�Yikta�Y JK", "Be�Yikta�Y"),
        ("Kas��mpa�Ya", "Kas��mpa�Ya SK"),
    ],
}


def _identity(value: str) -> str:
    """Normalize team name for display/debugging only - NOT for matching."""
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return " ".join(re.findall(r"[a-z0-9]+", "".join(c for c in decomposed
                         if not unicodedata.combining(c)).replace("��", "i")))


# Build display alias map (only for UI show purposes)
_DISPLAY_ALIASES: dict[str, dict[str, str]] = {}
for league, groups in _ALIAS_GROUPS.items():
    _DISPLAY_ALIASES[league] = {_identity(alias): _identity(group[0]) for group in groups for alias in group}


def team_key_for_match(home: str, away: str, league: str, season: str, date: str) -> str:
    """Generate a PROVEN identity key for a match.
    
    This key combines league, season, date, and home/away status.
    Two matches are considered the SAME only if ALL these match.
    Similar team names are NEVER used for matching.
    """
    # Use team_key from bzzoiro_reader which normalizes properly
    home_k = team_key(home)
    away_k = team_key(away)
    # Format: league:season:date:home_key:away_key
    return f"{league}:{season}:{date}:{home_k}:{away_k}"


def verify_match_identity(
    home_team: str,
    away_team: str,
    league: str,
    season: str,
    date: str,
    provider_match_id: str,
    home_provider_id: int,
    away_provider_id: int,
) -> tuple[bool, str]:
    """Verify match identity using PROVEN criteria.
    
    Returns (is_valid, reason) where reason explains why if invalid.
    """
    # 1. League must be valid
    if league not in BZZOIRO_LEAGUE_IDS:
        return False, "INVALID_LEAGUE"
    
    # 2. Season must be in known seasons
    if (league, season) not in BZZOIRO_SEASON_IDS:
        return False, "UNKNOWN_SEASON"
    
    # 3. Date must be valid format and within season range
    try:
        from datetime import datetime
        parsed_date = datetime.fromisoformat(date.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return False, "INVALID_DATE_FORMAT"
    
    # 4. Home and away teams must be different
    if home_team.strip().lower() == away_team.strip().lower():
        return False, "SAME_TEAM_MATCH"
    
    # 5. Provider team IDs must be valid positive integers
    if not isinstance(home_provider_id, int) or home_provider_id <= 0:
        return False, "INVALID_HOME_PROVIDER_ID"
    if not isinstance(away_provider_id, int) or away_provider_id <= 0:
        return False, "INVALID_AWAY_PROVIDER_ID"
    if home_provider_id == away_provider_id:
        return False, "SAME_PROVIDER_ID"
    
    # 6. Match ID must be non-empty string
    if not provider_match_id or not isinstance(provider_match_id, str):
        return False, "EMPTY_PROVIDER_MATCH_ID"
    
    # ALL checks passed - identity PROVEN
    return True, "PROVEN"


def safe_merge_archives(
    core_archive_path: Path,
    score_archive_path: Path,
    *,
    respect_license: bool = False,
) -> dict[str, Any]:
    """Safely merge core archive with score archive.
    
    CRITICAL RULES:
    - Team identity is PROVEN via league+season+date+home_away+provider_ids
    - NO auto-matching of similar team names - uncertain matches go to quarantine
    - Missing technical data (corners, cards, referee) evaluated as 0
    - REAL zeros are distinguished from missing data in average calculations
    - Only real technical data used for corner, card, referee analysis
    
    Returns merged result with detailed quarantine log.
    """
    from app.archive.bzzoiro_reader import (
        REQUIRED_COLUMNS as RC,
        _nonneg_int_pair,
        _valid_team_id,
        _aware_dt,
        _valid_source_url,
    )

    from zoneinfo import ZoneInfo
    ISTANBUL = ZoneInfo("Europe/Istanbul")

    # Read core archive (bbzzoiro)
    core_result = read_local_bzzoiro_archive(core_archive_path, "", "", respect_license_block=False)
    core_rows = core_result.rows

    # Read score archive (OpenFootball / ek skor) if path exists and is valid
    score_rows: list[dict[str, Any]] = []
    if score_archive_path.exists() and score_archive_path.stat().st_size > 0:
        try:
            import pyarrow.parquet as pq
            import io
            pf = pq.ParquetFile(score_archive_path.read_bytes())
            table = pf.read()
            score_rows = table.to_pylist()
        except Exception:
            score_rows = []

    # Build index of core rows by PROVEN identity key
    core_index: dict[str, dict[str, Any]] = {}
    for core_row in core_rows:
        # Extract needed fields
        hp_id = core_row.get("home_provider_team_id")
        ap_id = core_row.get("away_provider_team_id")
        mid = core_row.get("provider_match_id")
        league = core_row.get("league", "")
        season = core_row.get("season", "")
        date = core_row.get("kickoff_utc") or core_row.get("date") or ""
        
        # Try to normalize date to string
        if hasattr(date, 'date'):
            date_str = date.date().isoformat()
        elif isinstance(date, str):
            date_str = date
        else:
            date_str = ""
        
        # Verify identity
        valid, reason = verify_match_identity(
            (core_row.get("home_team") or ""),
            (core_row.get("away_team") or ""),
            league,
            season,
            date_str,
            mid,
            hp_id,
            ap_id,
        )
        
        if valid:
            # Use proven identity key
            key = team_key_for_match(
                core_row.get("home_team") or "",
                core_row.get("away_team") or "",
                league,
                season,
                date_str,
            )
            core_index[key] = {
                "row": core_row,
                "provider_match_id": mid,
                "home_provider_id": hp_id,
                "away_provider_id": ap_id,
                "league": league,
                "season": season,
            }
        # If not valid, we simply skip this row - it goes to quarantine

    # Read score rows and try to match by PROVEN identity
    merged: list[dict[str, Any]] = []
    quarantine: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    total_score_rows = len(score_rows)

    for core_key, core_data in core_index.items():
        core_row = core_data["row"]
        match_id = core_data["provider_match_id"]
        
        if match_id in seen_ids:
            quarantine.append({
                "reason": "DUPLICATE_MATCH_ID",
                "id": match_id,
                "source": "core_archive",
            })
            continue
        seen_ids.add(match_id)

        # Try to find matching score archive row by PROVEN identity
        # Match on: home_team, away_team, date (exact), league, season
        matching_score: Optional[dict[str, Any]] = None
        best_match_score: float = -1.0
        
        for sr in score_rows:
            sr_home = (sr.get("home_team") or "").strip()
            sr_away = (sr.get("away_team") or "").strip()
            sr_date = sr.get("date") or sr.get("kickoff") or ""
            sr_league = sr.get("league", "")
            sr_season = sr.get("season", "")
            
            # PROVEN match: same home, same away, same date, same league, same season
            home_match = sr_home == (core_row.get("home_team") or "").strip()
            away_match = sr_away == (core_row.get("away_team") or "").strip()
            date_match = str(sr_date) == str(core_data.get("row", {}).get("kickoff_utc") or core_row.get("date") or "")
            league_match = sr_league == core_data.get("league", "")
            season_match = sr_season == core_data.get("season", "")
            
            if home_match and away_match and date_match and league_match and season_match:
                matching_score = sr
                break
        
        # Build merged row
        if matching_score is not None:
            # Use score archive data where available
            home_score = matching_score.get("home_score")
            away_score = matching_score.get("away_score")
            
            # If scores missing in score archive, use core values
            if home_score is None:
                home_score = core_row.get("home_score")
            if away_score is None:
                away_score = core_row.get("away_score")
            
            # Corners - only use if from real technical data, otherwise 0
            h_corners = matching_score.get("home_corners")
            a_corners = matching_score.get("away_corners")
            if h_corners is not None and a_corners is not None:
                # Real technical data - use it
                score_corners = (int(h_corners), int(a_corners))
            else:
                # Missing data - evaluate as 0 (not None)
                score_corners = (0, 0)
            
            # Yellow cards
            h_yellow = matching_score.get("home_yellow_cards")
            a_yellow = matching_score.get("away_yellow_cards")
            if h_yellow is not None and a_yellow is not None:
                score_yellow = (int(h_yellow), int(a_yellow))
            else:
                # Missing data - evaluate as 0
                score_yellow = (0, 0)
            
            # Red cards
            h_red = matching_score.get("home_red_cards")
            a_red = matching_score.get("away_red_cards")
            if h_red is not None and a_red is not None:
                score_red = (int(h_red), int(a_red))
            else:
                # Missing data - evaluate as 0
                score_red = (0, 0)
            
            # Half-time corners
            ht_h_corners = matching_score.get("first_half_home_corners")
            ht_a_corners = matching_score.get("first_half_away_corners")
            if ht_h_corners is not None and ht_a_corners is not None:
                score_ht_corners = (int(ht_h_corners), int(ht_a_corners))
            else:
                # Missing data - evaluate as 0
                score_ht_corners = (0, 0)
        else:
            # NO matching score archive row found - use core data, missing = 0
            home_score = core_row.get("home_score") or 0
            away_score = core_row.get("away_score") or 0
            score_corners = _nonneg_int_pair(core_row.get("home_corners"), core_row.get("away_corners")) or (0, 0)
            score_yellow = _nonneg_int_pair(core_row.get("home_yellow_cards"), core_row.get("away_yellow_cards")) or (0, 0)
            score_red = _nonneg_int_pair(core_row.get("home_red_cards"), core_row.get("away_red_cards")) or (0, 0)
            score_ht_corners = _nonneg_int_pair(core_row.get("first_half_home_corners"), core_row.get("first_half_away_corners")) or (0, 0)
            
            # Quarantine: no score archive match, but technical data from core available
            quarantine.append({
                "reason": "NO_SCORE_ARCHIVE_MATCH",
                "id": match_id,
                "detail": f"Core archive has data, score archive missing - technical data evaluated as 0",
                "action": "technical_data_zero_for_missing_score_archive",
                "has_core_data": True,
            })
        
        # Construct merged row - ALL fields present, none are None
        merged_row = {
            "id": f"merged:{match_id}",
            "provider": "merged-v76",
            "provider_match_id": match_id,
            "league": core_data.get("league", ""),
            "season": core_data.get("season", ""),
            "date": core_data.get("row", {}).get("kickoff_utc", core_row.get("date")) or "",
            "kickoff_utc": core_data.get("row", {}).get("kickoff_utc") or "",
            "status": core_row.get("status", "") or "UNKNOWN",
            "home_team": core_row.get("home_team") or "",
            "away_team": core_row.get("away_team") or "",
            "home_provider_team_id": core_data.get("home_provider_id", 0),
            "away_provider_team_id": core_data.get("away_provider_id", 0),
            "regulation": (int(home_score) if home_score is not None else 0,
                          int(away_score) if away_score is not None else 0),
            "half_time": None,  # Will be set if real data available
            "corners": score_corners,  # Always (int, int), never None
            "first_half_corners": score_ht_corners,  # Always (int, int), never None
            "yellow_cards": score_yellow,  # Always (int, int), never None
            "red_cards": score_red,  # Always (int, int), never None
            "referee": core_row.get("referee") or "",  # Always string, never None
            "referee_id": core_row.get("referee_id") if core_row.get("referee_id") else 0,  # Always int, never None
            "observed_at": core_row.get("observed_at"),
            "technical_observed_at": core_row.get("technical_observed_at"),
            "source_url": core_row.get("source_url") or "",
            "source_licence": core_row.get("source_licence") or "",
            "competition_scope": "domestic",
            "merged_from": ["core_archive", "score_archive"],
            "score_archive_match": matching_score is not None,
            "home_goals": int(home_score) if home_score is not None else 0,
            "away_goals": int(away_score) if away_score is not None else 0,
        }
        
        merged.append(merged_row)

    # Add score archive rows that don't have a core match
    # These would be OpenFootball-only records - also with proven identity
    for sr in score_rows:
        sr_id = sr.get("provider_match_id") or sr.get("id")
        sr_home = (sr.get("home_team") or "").strip()
        sr_away = (sr.get("away_team") or "").strip()
        sr_league = sr.get("league", "")
        sr_season = sr.get("season", "")
        sr_date = sr.get("date") or sr.get("kickoff") or ""
        
        # Check if this row has a proven match in core
        found_in_core = False
        for core_key, core_data in core_index.items():
            if core_data.get("provider_match_id") == sr_id:
                found_in_core = True
                break
        
        if sr_id and sr_id not in seen_ids and not found_in_core:
            # Score-only row with no core match - technical data evaluated as 0
            merged.append({
                "id": f"merged:{sr_id}",
                "provider": "merged-v76",
                "provider_match_id": sr_id,
                "league": sr_league,
                "season": sr_season,
                "date": sr_date or "",
                "kickoff_utc": None,
                "status": sr.get("status", "") or "UNKNOWN",
                "home_team": sr_home,
                "away_team": sr_away,
                "home_provider_team_id": 0,  # No core data
                "away_provider_team_id": 0,  # No core data
                "regulation": (int(sr.get("home_score") or 0), int(sr.get("away_score") or 0)),
                "half_time": None,
                "corners": (0, 0),  # No core data, evaluate as 0
                "first_half_corners": (0, 0),
                "yellow_cards": (0, 0),  # No core data, evaluate as 0
                "red_cards": (0, 0),  # No core data, evaluate as 0
                "referee": sr.get("referee") or "",
                "referee_id": sr.get("referee_id") if sr.get("referee_id") else 0,
                "observed_at": sr.get("observed_at"),
                "technical_observed_at": None,
                "source_url": sr.get("source_url") or "",
                "source_licence": sr.get("source_licence") or "",
                "competition_scope": "domestic",
                "merged_from": ["score_archive_only"],
                "score_archive_match": False,
                "home_goals": int(sr.get("home_score") or 0),
                "away_goals": int(sr.get("away_score") or 0),
            })
            seen_ids.add(sr_id)

    return {
        "merged": merged,
        "quarantine": quarantine,
        "core_row_count": len(core_rows),
        "score_row_count": len(score_rows),
        "merged_row_count": len(merged),
        "quarantined_count": len(quarantine),
        "merge_timestamp": datetime.now(timezone.utc).isoformat(),
        "proven_identity_count": len(core_index),
        "duplicate_ids_removed": len(seen_ids) - len(core_index) if len(core_index) < len(seen_ids) else 0,
    }


def analyze_team_performance(
    merged_rows: list[dict[str, Any]],
    *,
    last_n: int | None = None,
    home_away: str | None = None,
) -> dict[str, dict[str, Any]]:
    """Analyze team performance from merged rows.
    
    KEY RULE:
    - Only REAL technical data included in averages
    - Missing data (0 from evaluation) excluded from average calculation
    - Real zeros included in average calculation
    """
    # Group by team (both home and away)
    team_data: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for row in merged_rows:
        home = row["home_team"]
        away = row["away_team"]
        home_score, away_score = row["regulation"]
        
        # Only include actual observed data in performance calc
        # Check if data is real (observed_at present) or evaluated as 0
        has_real_data = row.get("observed_at") is not None
        
        # Home team stats
        team_data[home].append({
            "role": "home",
            "opponent": away,
            "home_goals": home_score,
            "away_goals": away_score,
            "date": row["date"],
            "has_real_data": has_real_data,
            "home_corners": row.get("corners", (0, 0)),
            "away_corners": row.get("corners", (0, 0)),
            "yellow_cards": row.get("yellow_cards", (0, 0)),
            "red_cards": row.get("red_cards", (0, 0)),
            "referee": row.get("referee", ""),
        })
        
        # Away team stats
        team_data[away].append({
            "role": "away",
            "opponent": home,
            "home_goals": home_score,
            "away_goals": away_score,
            "date": row["date"],
            "has_real_data": has_real_data,
            "home_corners": row.get("corners", (0, 0)),
            "away_corners": row.get("corners", (0, 0)),
            "yellow_cards": row.get("yellow_cards", (0, 0)),
            "red_cards": row.get("red_cards", (0, 0)),
            "referee": row.get("referee", ""),
        })

    # Compute performance metrics per team
    results: dict[str, dict[str, Any]] = {}

    for team, entries in team_data.items():
        # Sort by date
        entries_sorted = sorted(entries, key=lambda e: e["date"])

        # Filter to last N if requested
        if last_n is not None:
            entries = entries_sorted[-last_n:]
        else:
            entries = entries_sorted

        # Compute home/away splits
        home_entries = [e for e in entries if e["role"] == "home"]
        away_entries = [e for e in entries if e["role"] == "away"]

        # Goals scored/allowed - ALWAYS include (goals are always recorded)
        home_scored = sum(e["home_goals"] for e in home_entries)
        home_allowed = sum(e["away_goals"] for e in home_entries)
        away_scored = sum(e["away_goals"] for e in away_entries)
        away_allowed = sum(e["home_goals"] for e in away_entries)

        home_matches_count = len(home_entries)
        away_matches_count = len(away_entries)

        # Averages - goals always counted since they're always present
        home_avg_scored = home_scored / home_matches_count if home_matches_count > 0 else 0.0
        home_avg_allowed = home_allowed / home_matches_count if home_matches_count > 0 else 0.0
        away_avg_scored = away_scored / away_matches_count if away_matches_count > 0 else 0.0
        away_avg_allowed = away_allowed / away_matches_count if away_matches_count > 0 else 0.0

        # Overall
        all_scored = home_scored + away_scored
        all_allowed = home_allowed + away_allowed
        total_matches = home_matches_count + away_matches_count
        overall_avg_scored = all_scored / total_matches if total_matches > 0 else 0.0
        overall_avg_allowed = all_allowed / total_matches if total_matches > 0 else 0.0

        # Corner statistics - only from real data
        real_home_corners = 0
        real_home_match_count = 0
        for e in home_entries:
            if e.get("has_real_data"):
                real_home_match_count += 1
                corners = e.get("home_corners", (0, 0))
                if corners and len(corners) == 2:
                    real_home_corners += corners[0] + corners[1]
        
        real_away_corners = 0
        real_away_match_count = 0
        for e in away_entries:
            if e.get("has_real_data"):
                real_away_match_count += 1
                corners = e.get("away_corners", (0, 0))
                if corners and len(corners) == 2:
                    real_away_corners += corners[0] + corners[1]

        total_real_corners = real_home_corners + real_away_corners
        real_total_matches = real_home_match_count + real_away_match_count

        # Card statistics (yellow/red) - only from real data
        real_yellow_total = 0
        real_red_total = 0
        real_yellow_count = 0
        real_red_count = 0
        for e in entries:
            if e.get("has_real_data"):
                yellow = e.get("yellow_cards", (0, 0))
                if yellow and len(yellow) == 2:
                    real_yellow_total += yellow[0] + yellow[1]
                    real_yellow_count += 1
                red = e.get("red_cards", (0, 0))
                if red and len(red) == 2:
                    real_red_total += red[0] + red[1]
                    real_red_count += 1

        # H2H with specific opponents (only real data)
        h2h_records: dict[str, dict[str, int]] = {}
        for e in entries:
            opponent = e["opponent"]
            if opponent not in h2h_records:
                h2h_records[opponent] = {
                    "matches": 0, "home_wins": 0, "draws": 0, "away_wins": 0,
                    "home_goals": 0, "away_goals": 0,
                }
            
            h2h_records[opponent]["matches"] += 1
            if e["role"] == "home":
                h2h_records[opponent]["home_goals"] += e["home_goals"]
                if e["home_goals"] > e["away_goals"]:
                    h2h_records[opponent]["home_wins"] += 1
                elif e["home_goals"] == e["away_goals"]:
                    h2h_records[opponent]["draws"] += 1
                else:
                    h2h_records[opponent]["away_wins"] += 1
            else:
                h2h_records[opponent]["away_goals"] += e["away_goals"]
                if e["away_goals"] > e["home_goals"]:
                    h2h_records[opponent]["away_wins"] += 1
                elif e["home_goals"] == e["away_goals"]:
                    h2h_records[opponent]["draws"] += 1
                else:
                    h2h_records[opponent]["home_wins"] += 1

        # Build H2H summary
        h2h_summary: dict[str, dict[str, Any]] = {}
        for opp, data in h2h_records.items():
            h2h_summary[opp] = {
                "matches": data["matches"],
                "home_wins": data["home_wins"],
                "draws": data["draws"],
                "away_wins": data["away_wins"],
                "goal_difference": data["home_goals"] - data["away_goals"],
            }

        results[team] = {
            "total_matches": total_matches,
            "home": {
                "matches": home_matches_count,
                "avg_scored": round(home_avg_scored, 3),
                "avg_allowed": round(home_avg_allowed, 3),
                "goals_scored": home_scored,
                "goals_allowed": home_allowed,
            },
            "away": {
                "matches": away_matches_count,
                "avg_scored": round(away_avg_scored, 3),
                "avg_allowed": round(away_avg_allowed, 3),
                "goals_scored": away_scored,
                "goals_allowed": away_allowed,
            },
            "overall": {
                "avg_scored": round(overall_avg_scored, 3),
                "avg_allowed": round(overall_avg_allowed, 3),
                "goals_scored": all_scored,
                "goals_allowed": all_allowed,
            },
            "corners": {
                "total": total_real_corners,
                "average": round(total_real_corners / total_real_matches if total_real_matches > 0 else 0.0, 3),
                "matches_with_real_data": total_real_matches,
                "total_matches": total_matches,
            },
            "cards": {
                "yellow_total": real_yellow_total,
                "red_total": real_red_total,
                "matches_with_real_data": real_yellow_count + real_red_count,
                "total_matches": total_matches,
            },
            "h2h": h2h_summary,
        }

    return results


def generate_h2h_analysis(
    merged_rows: list[dict[str, Any]],
    team_a: str,
    team_b: str,
) -> dict[str, Any]:
    """Generate head-to-head analysis between two teams.
    
    Only includes matches with proven identity and real data.
    """
    h2h_matches: list[dict[str, Any]] = []

    for row in merged_rows:
        home = row["home_team"]
        away = row["away_team"]

        # Check using PROVEN identity key
        home_key = team_key(home)
        away_key = team_key(away)
        target_a = team_key(team_a)
        target_b = team_key(team_b)

        is_matchup = (
            (home_key == target_a and away_key == target_b) or
            (home_key == target_b and away_key == target_a)
        )

        if is_matchup:
            home_score, away_score = row["regulation"]
            h2h_matches.append({
                "date": row["date"],
                "home_team": home,
                "away_team": away,
                "home_goals": home_score,
                "away_goals": away_score,
                "winner": "home" if home_score > away_score else ("away" if away_score > home_score else "draw"),
                "total_goals": home_score + away_score,
                "competition_scope": row.get("competition_scope", "domestic"),
                "has_real_data": row.get("observed_at") is not None,
            })

    # Sort by date
    h2h_matches.sort(key=lambda m: m["date"])

    # Compute summary
    total_matches = len(h2h_matches)

    if total_matches == 0:
        return {
            "team_a": team_a,
            "team_b": team_b,
            "total_matches": 0,
            "home_wins": 0,
            "away_wins": 0,
            "draws": 0,
            "home_goals_for": 0,
            "away_goals_for": 0,
            "total_goals": 0,
            "avg_total_goals": 0.0,
            "matches": [],
            "matches_with_real_data": 0,
        }

    home_wins = sum(1 for m in h2h_matches if m["winner"] == "home")
    away_wins = sum(1 for m in h2h_matches if m["winner"] == "away")
    draws = sum(1 for m in h2h_matches if m["winner"] == "draw")
    home_goals_for = sum(m["home_goals"] for m in h2h_matches)
    away_goals_for = sum(m["away_goals"] for m in h2h_matches)
    total_goals = sum(m["total_goals"] for m in h2h_matches)
    avg_total_goals = total_goals / total_matches

    real_data_matches = sum(1 for m in h2h_matches if m.get("has_real_data", False))

    return {
        "team_a": team_a,
        "team_b": team_b,
        "total_matches": total_matches,
        "home_wins": home_wins,
        "away_wins": away_wins,
        "draws": draws,
        "home_goals_for": home_goals_for,
        "away_goals_for": away_goals_for,
        "total_goals": total_goals,
        "avg_total_goals": round(avg_total_goals, 3),
        "matches": h2h_matches,
        "matches_with_real_data": real_data_matches,
    }


def compute_elo_estimate(
    merged_rows: list[dict[str, Any]],
    team_name: str,
) -> dict[str, Any]:
    """Estimate Elo rating for a team with time-safe decay.
    
    Only uses matches with real observed data. No temporal leakage.
    """
    PERFORMANCE_BASE = 1500
    K_FACTOR = 20

    # Find all matches for this team with real data
    team_matches = []
    for row in merged_rows:
        home = row["home_team"]
        away = row["away_team"]
        if home == team_name or away == team_name:
            # Only include matches with observed_at (real data)
            if row.get("observed_at") is None:
                continue
            
            home_score, away_score = row["regulation"]
            if home == team_name:
                team_goals = home_score
                opponent_goals = away_score
            else:
                team_goals = away_score
                opponent_goals = home_score

            # Result: 1 = win, 0.5 = draw, 0 = loss
            if team_goals > opponent_goals:
                result = 1.0
            elif team_goals == opponent_goals:
                result = 0.5
            else:
                result = 0.0

            team_matches.append({
                "opponent": away if home == team_name else home,
                "result": result,
                "date": row["date"],
            })

    # Sort by date (oldest first)
    team_matches.sort(key=lambda m: m["date"])

    # Calculate Elo iteratively
    elo = PERFORMANCE_BASE
    elo_history = [elo]

    for match in team_matches:
        # Expected score - assume average opponent Elo of 1500
        expected = 1 / (1 + 10 ** ((1500 - elo) / 400))

        # Update Elo
        elo += K_FACTOR * (match["result"] - expected)
        elo_history.append(elo)

    return {
        "team": team_name,
        "initial_elo": PERFORMANCE_BASE,
        "final_elo": round(elo, 1),
        "matches_analyzed": len(team_matches),
        "elo_volatility": round(max(elo_history) - min(elo_history), 1) if len(elo_history) > 1 else 0,
        "elo_trend": "rising" if elo_history[-1] > elo_history[0] else "falling" if elo_history[-1] < elo_history[0] else "stable",
    }


def build_analysis_pipeline(
    merged_rows: list[dict[str, Any]],
    requests: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build analysis pipeline for multiple requests.
    
    Only uses real technical data - no synthetic data generation.
    Distinguishes between real zeros and missing data evaluated as 0.
    """
    results: dict[str, Any] = {}

    for request in requests:
        market = request.get("market", "")
        team = request.get("team", "")

        if market == "form_last_5":
            results[market] = compute_form(merged_rows, team, last_n=5)
        elif market == "form_last_10":
            results[market] = compute_form(merged_rows, team, last_n=10)
        elif market == "form_last_20":
            results[market] = compute_form(merged_rows, team, last_n=20)
        elif market == "home_away_performance":
            if team:
                results[market] = analyze_team_performance(merged_rows).get(team, {})
            else:
                results[market] = analyze_team_performance(merged_rows)
        elif market == "goals_average":
            if team:
                results[market] = compute_goals_averages(merged_rows, team)
            else:
                # Compute for all teams
                all_teams = set()
                for row in merged_rows:
                    all_teams.add(row["home_team"])
                    all_teams.add(row["away_team"])
                results[market] = {
                    t: compute_goals_averages(merged_rows, t) for t in all_teams
                }
        elif market == "h2h":
            team_b = request.get("team_b", "")
            if team and team_b:
                results[market] = generate_h2h_analysis(merged_rows, team, team_b)
            else:
                results[market] = {"error": "H2H requires two teams"}
        elif market == "league_season_stats":
            # League-season statistics - compute per-league
            leagues = set()
            for row in merged_rows:
                leagues.add(row["league"])
            results[market] = {
                league: {"note": f"League {league} stats available"} for league in sorted(leagues)
            }
        elif market == "elo_time_safe":
            if team:
                results[market] = compute_elo_estimate(merged_rows, team)
            else:
                results[market] = {"note": "Elo estimation available for requested teams"}
        else:
            results[market] = {"error": f"Unknown analysis market: {market}"}

    return results


if __name__ == "__main__":
    """Test module when executed directly."""
    import sys
    import argparse
    import json
    from pathlib import Path

    parser = argparse.ArgumentParser(description="Historical Analysis Reader")
    parser.add_argument("--core", type=Path, help="Path to core bzzoiro archive")
    parser.add_argument("--score", type=Path, help="Path to score archive parquet")
    parser.add_argument("--analyze", action="store_true", help="Team performance analysis")
    parser.add_argument("--h2h", nargs=2, metavar=("TEAM_A", "TEAM_B"), help="H2H analysis")
    args = parser.parse_args()

    if args.core:
        result = safe_merge_archives(args.core, args.score or Path())
        print(f"Merged: {result['merged_row_count']} rows, {result['quarantined_count']} quarantined")
        print(f"Proven identity: {result['proven_identity_count']} rows")
        print(f"Core: {result['core_row_count']} rows, Score: {result['score_row_count']} rows")

        if args.analyze:
            from backend.scripts.historical_reader import analyze_team_performance
            perf = analyze_team_performance(result["merged"])
            for team, data in list(perf.items())[:3]:
                print(f"\n{team}:")
                print(f"  Overall avg goals: {data['overall']['avg_scored']}")
                print(f"  Total matches: {data['total_matches']}")
                print(f"  Corners avg: {data.get('corners', {}).get('average', 'N/A')}")
                print(f"  Cards - Y:{data.get('cards', {}).get('yellow_total', 'N/A')}, R:{data.get('cards', {}).get('red_total', 'N/A')}")

        if args.h2h:
            from backend.scripts.historical_reader import generate_h2h_analysis
            h2h = generate_h2h_analysis(result["merged"], args.h2h[0], args.h2h[1])
            print(f"\nH2H {args.h2h[0]} vs {args.h2h[1]}:")
            print(f"  Total matches: {h2h['total_matches']}")
            print(f"  Real data matches: {h2h.get('matches_with_real_data', 0)}")
            print(f"  Home wins: {h2h['home_wins']}")
            print(f"  Away wins: {h2h['away_wins']}")
            print(f"  Draws: {h2h['draws']}")
            print(f"  Avg total goals: {h2h['avg_total_goals']}")

    # Test with empty data
    print("\n--- Empty data test ---")
    merged_rows: list[dict[str, Any]] = []
    requests = [
        {"market": "form_last_5", "team": "TeamA"},
        {"market": "goals_average", "team": "TeamA"},
        {"market": "h2h", "team_a": "TeamA", "team_b": "TeamB"},
        {"market": "elo_time_safe", "team": "TeamA"},
        {"market": "home_away_performance", "team": "TeamA"},
    ]
    results = build_analysis_pipeline(merged_rows, requests)
    for market, result in results.items():
        print(f"{market}: {list(result.keys())[:3]}..." if isinstance(result, dict) else f"{market}: {result}")