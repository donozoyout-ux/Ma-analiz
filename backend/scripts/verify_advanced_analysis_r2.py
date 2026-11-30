"""Run the V2 API against integrity-checked R2 objects and write a test report."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.analysis.r2_match_analysis import ISTANBUL
from app.api import advanced_match_analysis as api
from app.api.r2_match_analysis import load
from app.main import app

SAMPLES = {
    "de.bl1": ("FC Bayern München", "Borussia Dortmund"),
    "en.pl": ("Manchester United FC", "Liverpool FC"),
    "es.1": ("Athletic Club", "FC Barcelona"),
    "it.1": ("AC Milan", "Inter Milan"),
    "fr.1": ("Le Havre AC", "Paris Saint-Germain FC"),
    "be.1": ("Sporting Charleroi", "Club Brugge"),
    "tr.1": ("Galatasaray", "Fenerbahçe"),
}
SEASON = "2024-2025"


def readback(league):
    return league, load(league, SEASON)


def verify():
    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = dict(pool.map(readback, SAMPLES))

    output = {}
    with patch.object(api, "load", lambda league, season: rows[league]), TestClient(app) as client:
        for league, (team, preferred_opponent) in SAMPLES.items():
            opponents = {row[key] for row in rows[league] for key in ("home_team", "away_team")}
            assert team in opponents, (league, team)
            opponent = preferred_opponent if preferred_opponent in opponents else sorted(opponents - {team})[0]
            scope = {"league": league, "season": SEASON, "last": 10}

            def get(path, **params):
                response = client.get(f"/api/v1/analysis/v2/{path}", params={**scope, **params})
                assert response.status_code == 200, (league, path, response.text)
                return response.json()

            form = get("team-form", team=team)
            goals = get("goal-trends", team=team)["goal_trends"]
            compared = get("match-comparison", home_team=team, away_team=opponent)
            past = get("match-comparison", home_team=team, away_team=opponent, before="2025-05-01")
            latest = datetime.fromisoformat(form["cutoff"])
            eligible = [row for row in rows[league] if team in (row["home_team"], row["away_team"])
                        and row["regulation"] is not None and row["date"] < latest.date().isoformat()
                        and (row["observed_at"] is None or row["observed_at"] < latest)]
            assert form["status"] == "AVAILABLE" and form["coverage"]["eligible"] == len(eligible) >= 20, league
            assert goals["matches"] == form["form"]["matches"] == 10, league
            assert compared["status"] == "AVAILABLE", league
            assert past["mode"] == "historical", league
            for profile in past["teams"]:
                for sample in (profile["form"], profile["home"], profile["away"]):
                    if sample["matches"]:
                        assert sample["last_date"] < "2025-05-01", league
                        assert datetime.fromisoformat(sample["latest_observation"]) < datetime.fromisoformat(past["cutoff"])
            output[league] = {"team": team, "opponent": opponent, "eligible": len(eligible),
                              "windows": form["windows"], "over_2_5": goals["total_goals"]["2.5"]["over"],
                              "btts": goals["both_teams_score"]["yes"], "half_time": goals["half_time"]["matches"],
                              "comparison": compared["assessment"], "historical_status": past["status"]}
            recent = form["form"]
            print(league, team, f'n={recent["matches"]}/{len(eligible)}',
                  f'W/D/L={recent["wins"]}/{recent["draws"]}/{recent["losses"]}',
                  f'PPG={recent["points_per_match"]}', f'GF/GA={recent["goals_for"]}/{recent["goals_against"]}',
                  f'O2.5={output[league]["over_2_5"]["hits"]}/10', past["status"], flush=True)
    Path("advanced-analysis-r2-results.json").write_text(
        json.dumps({"season": SEASON, "checked_at": datetime.now(ISTANBUL).isoformat(), "results": output},
                   ensure_ascii=False, indent=2), encoding="utf-8",
    )


if __name__ == "__main__":
    verify()
