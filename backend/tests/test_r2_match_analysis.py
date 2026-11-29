"""Offline contracts for availability, form and chronologically held-out scenarios."""
from dataclasses import replace
from datetime import date, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.analysis import r2_match_analysis as engine
from app.api import r2_match_analysis as api
from app.main import app
from test_bundesliga_r2_archive import setup_archive


def at(day, hour=0):
    return datetime(2025, 1, day, hour, tzinfo=engine.ISTANBUL)


def row(match, day, home, away, score, observed=None):
    return {"id": match, "date": f"2025-01-{day:02}", "home_team": home, "away_team": away,
            "regulation": score, "observed_at": at(10) if observed is None else observed}


def reference_rows():
    return [row(f"h{i}", i + 1, "A", "Opponent", [2, 0]) for i in range(5)] + [
        row(f"a{i}", i + 1, "Opponent", "B", [1, 0]) for i in range(5)
    ]


def test_stats_use_scores_and_same_strict_cutoff_for_both_teams():
    rows = reference_rows() + [
        row("missing", 12, "A", "B", None),
        row("late-snapshot", 13, "A", "B", [0, 8], at(16)),
        row("at-cutoff", 14, "A", "B", [0, 8], at(15)),
        row("same-day", 15, "A", "B", [0, 8]),
        row("future", 16, "A", "B", [0, 8]),
    ]
    report = engine.compare(engine.deduplicate(rows), "A", "B", date(2025, 1, 15))
    home, away = report["teams"]
    assert report["expected"] == "HOME_EDGE"
    assert report["cutoff"] == report["reference_cutoff"] == at(15).isoformat()
    assert home["sample"] == away["sample"] == 5
    assert home["unscored"] == 1
    assert home["not_available_at_cutoff"] == away["not_available_at_cutoff"] == 2
    assert home["home"]["clean_sheets"] == 5
    assert home["last5"]["win_rate"] == 1 and away["last10"]["wins"] == 0
    assert away["last10"]["goals_for"] == 0 and away["away"]["goals_against"] == 1
    assert home["away"] == {"matches": 0}


def test_no_inference_below_minimum_or_without_observation_time():
    rows = [{**item, "observed_at": None} for item in reference_rows()]
    report = engine.compare(engine.deduplicate(rows), "A", "B", date(2025, 1, 15))
    assert report["status"] == "INSUFFICIENT_DATA"
    assert report["reason"] == "AVAILABILITY_UNPROVEN"
    assert "expected" not in report and "teams" not in report
    small = engine.compare(engine.deduplicate(reference_rows()[:2]), "A", "B", date(2025, 1, 15))
    assert small["reason"] == "MINIMUM_MATCHES_NOT_MET"


def test_duplicate_match_is_counted_once_and_conflicting_score_is_rejected():
    sample = row("a", 1, "A", "B", [0, 0])
    duplicate = {**sample, "id": "alias", "home_team": " a "}
    assert len(engine.deduplicate([sample, duplicate])) == 1
    with pytest.raises(ValueError, match="ARCHIVE_MATCH_SCORE_CONFLICT"):
        engine.deduplicate([sample, {**duplicate, "regulation": [1, 0]}])


def test_lessons_reserve_holdout_ids_and_exclude_missing_samples_and_outcomes():
    targets = engine.deduplicate([
        row("early", 12, "A", "B", [2, 0], at(21)),
        row("t1", 20, "A", "B", [0, 1], at(21)),
        row("t2", 20, "A", "C", [1, 1], at(21)),
        row("t3", 20, "B", "C", None, at(21)),
    ])
    # Earlier version of the holdout ID is excluded even with an eligible timestamp.
    reference = engine.deduplicate(reference_rows() + [row("t1", 8, "A", "B", [0, 3])])
    report = engine.evaluate(targets, reference)
    assert report["holdout_start"] == "2025-01-20"
    assert report["excluded"] == report["unscored_targets_excluded"] == 1
    assert len(report["scenarios"]) == 1
    scenario = report["scenarios"][0]
    assert scenario["sample"] == [5, 5]
    assert [c["sample"] for c in scenario["coverage"]] == [5, 5]
    assert (scenario["expected"], scenario["actual"], scenario["test_result"]) == (
        "HOME_EDGE", "AWAY_WIN", "DIVERGED")


def test_api_reads_verified_manifest_and_does_not_publish_target_scores(monkeypatch):
    store, receipt = setup_archive(monkeypatch)
    store.client = SimpleNamespace(close=lambda: None)
    head = store.head_object
    monkeypatch.setattr(store, "head_object", lambda key: replace(head(key), last_modified=at(10)))
    monkeypatch.setattr(api, "R2ObjectStore", lambda **_: store)
    client = TestClient(app)
    params = {"league": "de.bl1", "season": "2024-2025"}
    response = client.get("/api/v1/analysis/r2/teams", params=params)
    assert response.status_code == 200 and "Bayern" in response.json()["teams"]
    assert "regulation" not in response.json()["fixtures"][0]
    proof_rows = engine.read_snapshot(store, *params.values())
    assert proof_rows[0]["observed_at"] == at(10) and proof_rows[0]["regulation"] == (2, 1)
    comparison = client.get("/api/v1/analysis/r2/compare", params={
        **params, "home": "Bayern", "away": "Dortmund", "day": "2024-11-01",
    })
    assert comparison.json()["status"] == "INSUFFICIENT_DATA"
    assert comparison.json()["fixture_in_archive"] is True
    assert comparison.json()["coverage"][0]["sample"] == 0
    store.put_object(receipt["key"], b"broken", content_type="application/octet-stream")
    assert client.get("/api/v1/analysis/r2/teams", params=params).status_code == 503
