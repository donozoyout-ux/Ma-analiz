"""Exercise pinned consumer PRs in isolated checkouts against audited R2 rows."""
import argparse
from collections import Counter
from datetime import datetime, timedelta
import json
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import r2_match_analysis as analysis
from app.analysis import r2_match_analysis as engine


def brief(response):
    try:
        data = response.json()
    except ValueError:
        return {"http": response.status_code}
    return {"http": response.status_code, **{k: data[k] for k in
            ("status", "detail", "played", "excluded", "scored_targets", "reason") if k in data},
            **({"fixtures": len(data["fixtures"])} if "fixtures" in data else {})}


def test(pr, raw):
    app = FastAPI()
    app.include_router(analysis.router)
    performance = None
    if pr == 89:
        from app.api import team_performance_r2 as performance
        from app.jobs import team_performance_r2 as compute
        app.include_router(performance.router)
    day = str(datetime.now(engine.ISTANBUL).date() + timedelta(days=1))
    client = TestClient(app, raise_server_exceptions=False)
    output = []
    for league in ("de.bl1", "tr.1", "fr.1", "it.1", "be.1"):
        rows = [{**row, "observed_at": datetime.fromisoformat(row["observed_at"])
                 if row["observed_at"] else None} for row in raw[league]]
        counts = Counter(name for row in rows if row["regulation"] is not None
                         for name in (row["home_team"], row["away_team"]))
        assert len(counts) >= 2
        home, away = [name for name, _ in counts.most_common(2)]
        scope = {"league": league, "season": "2024-2025"}
        cross = {**scope, "home": home, "away": away, "day": day}
        row = {"league": league, "verified_rows": len(rows), "sample_team": home}
        row["native_catalog"] = brief(client.get("/analysis/r2/teams", params=scope))
        row["native_compare"] = brief(client.get("/analysis/r2/compare", params=cross))
        row["native_lessons"] = brief(client.get("/analysis/r2/lessons", params=scope))
        if performance is not None:
            perf = {**scope, "team": home}
            row["native_performance"] = brief(client.get("/team-performance-r2", params=perf))
            with patch.object(compute, "_get_reader", return_value=lambda *_: rows):
                row["bridge_performance"] = brief(client.get("/team-performance-r2", params=perf))
                assert row["bridge_performance"]["played"] == counts[home]
        with patch.object(analysis, "load", return_value=rows):
            row["bridge_catalog"] = brief(client.get("/analysis/r2/teams", params=scope))
            row["bridge_compare"] = brief(client.get("/analysis/r2/compare", params=cross))
            row["bridge_lessons"] = brief(client.get("/analysis/r2/lessons", params=scope))
        assert row["bridge_catalog"] == {"http": 200, "fixtures": len(rows)}
        assert row["bridge_compare"]["http"] == row["bridge_lessons"]["http"] == 200
        assert row["bridge_compare"]["status"] in ("AVAILABLE", "INSUFFICIENT_DATA")
        output.append(row)
        print("CONSUMER_SCOPE", pr, json.dumps(row, ensure_ascii=False), flush=True)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("pr", type=int, choices=(88, 89))
    parser.add_argument("samples", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = test(args.pr, json.loads(args.samples.read_text(encoding="utf-8")))
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
