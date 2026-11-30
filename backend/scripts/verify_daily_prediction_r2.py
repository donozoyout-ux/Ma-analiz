"""V3 API readback for all seven leagues, against existing R2 only."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.analysis.r2_match_analysis import ISTANBUL, LEAGUES
from app.api import daily_prediction as api
from app.api.r2_match_analysis import load
from app.main import app


def readback(key):
    return key, load(*key)


def verify():
    season = "2024-2025"
    current = "2026-2027"
    keys = [(league, season) for league in LEAGUES]
    keys.extend((league, current) for league in LEAGUES if league != "tr.1")
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = dict(pool.map(readback, keys))
    reports = []
    with patch.object(api, "load", lambda league, year: rows[league, year]), TestClient(app) as client:
        def get(route, **params):
            response = client.get(f"/api/v1/analysis/v3/{route}", params=params)
            assert response.status_code == 200, (route, params, response.text)
            return response.json()

        for (league, year), fixtures in rows.items():
            today = datetime.now(ISTANBUL).date().isoformat()
            upcoming = [row for row in fixtures if row["date"] > today and row["regulation"] is None]
            target = upcoming[0] if upcoming else fixtures[-1]
            scope = {"league": league, "season": year}
            match = {**scope, "day": target["date"], "match_id": target["id"],
                     "home_team": target["home_team"], "away_team": target["away_team"]}
            analysis = get("daily-match", **match)
            historical = get("probabilities", **match, mode="historical")
            preview = get("probabilities", **match)
            evaluation = get("model-evaluation", **scope)
            assert analysis["match"]["id"] == target["id"] and analysis["match"]["kickoff_time"] is None
            assert historical["status"] == "INSUFFICIENT_TEMPORAL_EVIDENCE"
            assert "probabilities" not in historical
            if preview["status"] == "EXPERIMENTAL_PREVIEW":
                assert preview["publication_status"] == "UNPUBLISHED"
                assert all(round(sum(values.values()), 8) == 100 for values in preview["probabilities"].values())
            assert evaluation["status"] == "NOT_EVALUABLE" and evaluation["evaluated"] == 0
            report = {**scope, "fixtures": len(fixtures), "fixture": analysis["match"],
                      "analysis_status": analysis["status"], "comparison": [
                          {"team": team["team"], "last10": team["form"], "venue_last5": team[venue]}
                          for team, venue in zip(analysis["teams"], ("home", "away"), strict=True)
                      ], "historical_status": historical["status"], "preview": preview, "evaluation": evaluation}
            reports.append(report)
            print(league, year, len(fixtures), evaluation["sample_size"], analysis["status"], preview["status"], flush=True)
        blocked = client.get("/api/v1/analysis/v3/model-evaluation", params={"league": "tr.1", "season": current})
        assert (blocked.status_code, blocked.json()["detail"]) == (422, "BLOCKED_SOURCE_LICENSE")
    Path("daily-prediction-v3-r2-results.json").write_text(
        json.dumps(reports, ensure_ascii=False, indent=2), encoding="utf-8",
    )


if __name__ == "__main__":
    verify()
