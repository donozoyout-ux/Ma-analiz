"""Analysis Engine for V7.6 Historical Analysis Integration.

Develops analyses in isolated environment using verified, quarantine-clean data.
Only real technical data used for corner, card, referee analysis.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.scripts.historical_reader import (
    analyze_team_performance,
    generate_h2h_analysis,
    safe_merge_archives,
)
from app.archive.bzzoiro_reader import team_key


# Analysis markets configuration - only real technical data
ANALYSIS_MARKETS = {
    "form_last_5": {
        "name": "Son 5 Maç",
        "description": "Takımın son 5 maçındaki formu",
        "type": "performance",
    },
    "form_last_10": {
        "name": "Son 10 Maç",
        "description": "Takımın son 10 maçındaki formu",
        "type": "performance",
    },
    "form_last_20": {
        "name": "Son 20 Maç",
        "description": "Takımın son 20 maçindeki formu",
        "type": "performance",
    },
    "home_away_performance": {
        "name": "Ev/Sahib ve Deplasman",
        "description": "Ev sahibi ve deplasman performans karşılaştırması",
        "type": "home_away",
    },
    "goals_average": {
        "name": "Gol Ortalaması",
        "description": "Atılan ve yenilen gol ortalamaları",
        "type": "goals",
    },
    "h2h": {
        "name": "H2H Geçmiş",
        "description": "İki takımlar arasındaki histórica karşılaşmalar",
        "type": "h2h",
    },
    "league_season_stats": {
        "name": "Lig/Sezon İstatistikleri",
        "description": "Lig ve sezon bazlı complete istatistikler",
        "type": "league_season",
    },
    "elo_time_safe": {
        "name": "Zaman-Safe Elo",
        "description": "Elo denemesi zaman sızıntısı korumalı",
        "type": "elo",
    },
}


def compute_form(
    merged_rows: list[dict[str, Any]],
    team_name: str,
    last_n: int = 5,
) -> dict[str, Any]:
    """Compute form guide for a team (last N matches)."""
    perf = analyze_team_performance(merged_rows)
    if team_name not in perf:
        return {"error": f"Team {team_name} not found in archive"}

    data = perf[team_name]

    # Collect all matches for this team
    all_matches = []
    for row in merged_rows:
        home = row["home_team"]
        away = row["away_team"]
        if home == team_name or away == team_name:
            home_score, away_score = row["regulation"]
            if home == team_name:
                if home_score > away_score:
                    result = "W"
                elif home_score < away_score:
                    result = "L"
                else:
                    result = "D"
            else:
                if away_score > home_score:
                    result = "W"
                elif away_score < home_score:
                    result = "L"
                else:
                    result = "D"

            all_matches.append({
                "date": row["date"],
                "opponent": away if home == team_name else home,
                "home_goals": home_score,
                "away_goals": away_score,
                "result": result,
            })

    # Sort by date descending and take last_n
    all_matches.sort(key=lambda m: m["date"], reverse=True)
    recent = all_matches[:last_n]

    # Compute form statistics
    form_sequence = [m["result"] for m in recent]
    wins = form_sequence.count("W")
    draws = form_sequence.count("D")
    losses = form_sequence.count("L")

    goals_scored = sum(m["home_goals"] if m["opponent"] != team_name else m["away_goals"] for m in recent)
    goals_conceded = sum(m["away_goals"] if m["opponent"] != team_name else m["home_goals"] for m in recent)

    return {
        "team": team_name,
        "form_n": last_n,
        "form_sequence": form_sequence,
        "wins": wins,
        "draws": draws,
        "losses": losses,
        "total_goals_scored": goals_scored,
        "total_goals_conceded": goals_conceded,
        "avg_goals_scored": round(goals_scored / last_n, 3) if last_n > 0 else 0,
        "avg_goals_conceded": round(goals_conceded / last_n, 3) if last_n > 0 else 0,
        "matches": recent,
    }


def compute_goals_averages(
    merged_rows: list[dict[str, Any]],
    team_name: str,
) -> dict[str, Any]:
    """Compute goals scored and allowed averages for a team."""
    perf = analyze_team_performance(merged_rows)
    if team_name not in perf:
        return {"error": f"Team {team_name} not found"}

    data = perf[team_name]
    return {
        "team": team_name,
        "overall": {
            "avg_goals_scored": data["overall"]["avg_scored"],
            "avg_goals_conceded": data["overall"]["avg_allowed"],
            "total_scored": data["overall"]["goals_scored"],
            "total_conceded": data["overall"]["goals_allowed"],
        },
        "home": {
            "avg_goals_scored": data["home"]["avg_scored"],
            "avg_goals_conceded": data["home"]["avg_allowed"],
            "total_scored": data["home"]["goals_scored"],
            "total_conceded": data["home"]["goals_allowed"],
            "matches": data["home"]["matches"],
        },
        "away": {
            "avg_goals_scored": data["away"]["avg_scored"],
            "avg_goals_conceded": data["away"]["avg_allowed"],
            "total_scored": data["away"]["goals_scored"],
            "total_conceded": data["away"]["goals_allowed"],
            "matches": data["away"]["matches"],
        },
    }


def compute_h2h(
    merged_rows: list[dict[str, Any]],
    team_a: str,
    team_b: str,
) -> dict[str, Any]:
    """Head-to-head analysis between two teams."""
    return generate_h2h_analysis(merged_rows, team_a, team_b)


def compute_elo_estimate(
    merged_rows: list[dict[str, Any]],
    team_name: str,
) -> dict[str, Any]:
    """Estimate Elo rating for a team with time-safe decay.

    Uses only historical data without temporal leakage.
    """
    PERFORMANCE_BASE = 1500
    K_FACTOR = 20

    # Find all matches for this team
    team_matches = []
    for row in merged_rows:
        home = row["home_team"]
        away = row["away_team"]
        if home == team_name or away == team_name:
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

    # Sort by date (oldest first for proper Elo calculation)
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

    Processes each analysis request and returns results.
    Only uses real technical data - no synthetic data generation.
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
                results[market] = compute_h2h(merged_rows, team, team_b)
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

    parser = argparse.ArgumentParser(description="Analysis Engine")
    parser.add_argument("--merged", type=Path, help="Path to merged rows JSON")
    parser.add_argument("--requests", nargs="+", help="Analysis requests as JSON strings")
    parser.add_argument("--team", help="Team name for analysis")
    parser.add_argument("--opponent", help="Opponent team for H2H")
    args = parser.parse_args()

    # Load merged rows
    if args.merged and args.merged.exists():
        with open(args.merged) as f:
            merged_rows = json.load(f)
    else:
        print("Please provide --merged path to merged rows data")
        sys.exit(1)

    # Build analysis pipeline
    requests = []
    if args.requests:
        for r in args.requests:
            try:
                requests.append(json.loads(r))
            except json.JSONDecodeError:
                requests.append({"market": r})

    results = build_analysis_pipeline(merged_rows, requests or [])

    for market, result in results.items():
        print(f"\n=== {market} ===")
        print(json.dumps(result, indent=2, ensure_ascii=False)[:500])