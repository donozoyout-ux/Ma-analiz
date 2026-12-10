from dataclasses import replace
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.analysis import advanced_match_analysis as engine
from app.analysis.r2_match_analysis import deduplicate
from app.api import advanced_match_analysis as api
from app.api import r2_match_analysis as archive_api
from app.main import app
from test_bundesliga_r2_archive import setup_archive
from test_r2_match_analysis import at, reference_rows, row

BASE = "/api/v1/analysis/v2"
SCOPE = {"league": "de.bl1", "season": "2024-2025"}


def test_windows_order_venue_and_scoreless_fixtures():
    games = [row(str(day), day, "A" if day % 2 else "B", "B" if day % 2 else "A",
                 [2, 0] if day % 2 else [1, 1]) for day in range(1, 23)]
    games += [row("fixture", 23, "A", "B", None), row("future", 25, "A", "B", [0, 9]),
              {**games[0], "id": "another-id", "home_team": " a "}]
    report = engine.profile(deduplicate(games), " a ", at(24), True, 10)
    assert [report["windows"][str(n)]["matches"] for n in (5, 10, 20)] == [5, 10, 20]
    assert report["form"]["first_date"] == "2025-01-13"
    assert report["form"]["last_date"] == "2025-01-22"
    assert report["form"]["points_per_match"] == 2
    assert report["form"]["goals_for"] == 1.5
    assert report["form"]["goals_against"] == .5
    assert report["form"]["goal_difference"] == 10
    assert report["form"]["clean_sheet_rate"] == .5
    assert report["form"]["scoreless_rate"] == 0
    assert report["home"]["points_per_match"] == 3
    assert report["away"]["points_per_match"] == 1
    assert report["venue_windows"]["5"]["home"]["matches"] == 5
    assert report["venue_windows"]["10"]["home"]["goals_for"] == 2
    assert report["venue_windows"]["10"]["away"]["goals_against"] == 1
    assert report["venue_windows"]["20"]["away"]["matches"] == 11
    assert "goals_for" not in report["venue_windows"]["20"]["away"]
    assert report["coverage"] == {"unscored": 1, "unproven": 0, "eligible": 22, "requested": 10, "used": 10}


def test_goal_rates_and_separately_verified_half_time():
    scores = [[0, 0], [2, 1], [1, 2], [3, 0], [2, 2]]
    rows = [{**row(str(i), i + 1, "A", "B", score), "half_time": half}
            for i, (score, half) in enumerate(zip(scores, [None, [1, 0], [0, 1], [4, 0], None]))]
    result = engine.profile(rows, "B", at(15), True, 5)["goal_trends"]
    assert result["total_goals"]["2.5"]["over"] == {"hits": 4, "matches": 5, "rate": .8}
    assert result["total_goals"]["3.5"]["under"]["hits"] == 4
    assert result["both_teams_score"]["yes"]["rate"] == .6
    assert result["team_goals_over"]["1.5"]["rate"] == .4
    assert result["half_time"]["matches"] == 2
    assert result["half_time"]["wins"] == result["half_time"]["losses"] == 1
    assert engine.trends([], "A")["half_time"]["status"] == "NOT_AVAILABLE"


def test_historical_rejects_late_missing_and_same_day_evidence():
    rows = [{**one, "observed_at": None} for one in reference_rows()]
    rows += [row("on-day", 15, "A", "B", [5, 5], at(14)),
             row("at-cutoff", 12, "A", "B", [5, 5], at(15)),
             row("late", 13, "A", "B", [5, 5], at(16))]
    historical = engine.compare(rows, "A", "B", at(15), True, 5)
    current = engine.compare(rows, "A", "B", at(15), False, 5)
    assert historical["status"] == "INSUFFICIENT_TEMPORAL_EVIDENCE"
    assert historical["assessment"] is None
    assert historical["teams"][0]["form"]["matches"] == 0
    assert current["status"] == "AVAILABLE"
    assert current["teams"][0]["form"]["matches"] == 5
    small = engine.compare(reference_rows()[:-1], "A", "B", at(15), True, 5)
    assert small["status"] == "INSUFFICIENT_DATA" and small["assessment"] is None
    assert engine.evidence_cutoff("historical", date(2025, 1, 15), at(16)) == at(15)


def test_configured_weights_update_scores_and_equal_samples_abstain():
    report = engine.compare(reference_rows(), "A", "B", at(15), True, 5)
    assert report["assessment"]["advantage"] == "HOME_EDGE"
    assert report["assessment"]["scores"] == [93.33, 10]
    weighted = engine.compare(reference_rows(), "A", "B", at(15), True, 5,
                              weights={"form": 0, "venue": 0, "attack": 0, "defense": 1})
    assert weighted["assessment"]["scores"] == [100, 50]
    with pytest.raises(ValueError, match="INVALID_ANALYSIS_WEIGHTS"):
        engine.compare(reference_rows(), "A", "B", at(15), True, 5, weights={"form": 1})
    tied = [{**one, "regulation": [1, 1]} for one in reference_rows()]
    assert engine.compare(tied, "A", "B", at(15), True, 5)["assessment"]["advantage"] == "NET_AVANTAJ_YOK"


def test_v2_api_parameters_and_legacy_v1(monkeypatch):
    monkeypatch.setattr(api, "load", lambda *_: deduplicate(reference_rows()))
    client = TestClient(app)
    form = client.get(f"{BASE}/team-form", params={**SCOPE, "team": " Ａ ", "last": 20})
    assert form.json()["team"] == "A" and form.json()["coverage"]["used"] == 5
    trends = client.get(f"{BASE}/goal-trends", params={**SCOPE, "team": "A", "before": "2025-01-10"})
    assert trends.json()["status"] == "INSUFFICIENT_TEMPORAL_EVIDENCE"
    assert trends.json()["goal_trends"]["total_goals"]["0.5"]["over"]["rate"] is None
    for query in ({"league": "wrong"}, {"season": "1900-1901"}, {"last": 8},
                  {"team": "unknown"}, {"mode": "historical"}, {"before": "2999-01-01"}):
        assert client.get(f"{BASE}/team-form", params={**SCOPE, "team": "A", **query}).status_code == 422
    blocked = client.get(f"{BASE}/team-form", params={"league": "tr.1", "season": "2026-2027", "team": "A"})
    assert blocked.json()["detail"] == "BLOCKED_SOURCE_LICENSE"
    comparison = client.get(f"{BASE}/match-comparison", params={**SCOPE, "home_team": "A", "away_team": "B"})
    assert comparison.status_code == 200 and comparison.json()["assessment"]["advantage"] == "HOME_EDGE"
    assert "/api/v1/analysis/r2/compare" in app.openapi()["paths"]


@pytest.mark.parametrize("corrupt", ["manifest", "payload"])
def test_v2_fails_closed_on_corrupt_verified_archive(monkeypatch, corrupt):
    store, receipt = setup_archive(monkeypatch)
    store.client = SimpleNamespace(close=lambda: None)
    head = store.head_object
    monkeypatch.setattr(store, "head_object", lambda key: replace(info, last_modified=at(10))
                        if (info := head(key)) else None)
    monkeypatch.setattr(archive_api, "R2ObjectStore", lambda **_: store)
    params = {**SCOPE, "team": "Bayern"}
    client = TestClient(app)
    assert client.get(f"{BASE}/team-form", params=params).json()["form"]["matches"] == 1
    key = receipt["key"] if corrupt == "payload" else next(
        item.key for item in store.list_objects("") if "/manifests/" in item.key
    )
    store.put_object(key, b"corrupt", content_type="application/octet-stream")
    response = client.get(f"{BASE}/team-form", params=params)
    assert (response.status_code, response.json()["detail"]) == (503, "VERIFIED_ARCHIVE_UNAVAILABLE")

def test_incomplete_form_windows_only_return_coverage():
    from app.analysis.r2_match_analysis import compare

    rows = [row(str(day), day, "A", "B", [day, 0]) for day in range(1, 5)]
    advanced = engine.profile(rows, "A", at(15), True, 20)
    basic = compare(rows, "A", "B", date(2025, 1, 15))["profiles"][0]
    for profile in (advanced, basic):
        for size in (5, 10, 20):
            assert profile["windows"][str(size)] == {
                "status": "INSUFFICIENT_DATA", "required_matches": size, "matches": 4,
                "first_date": "2025-01-01", "last_date": "2025-01-04",
            }

    rows = [row(str(day), day, "A", "B", [day, 0]) for day in range(1, 13)]
    windows = engine.profile(rows, "A", at(15), True, 20)["windows"]
    assert windows["5"]["goals_for"] == 10
    assert windows["10"]["goals_for"] == 7.5
    assert windows["20"]["matches"] == 12 and "goals_for" not in windows["20"]



def test_cc0_source_reported_only_changes_descriptive_windows():
    from app.archive.bzzoiro_reader import BZZOIRO_POLICY_VERSION

    existing = {**row("licensed", 1, "A", "B", [0, 0], at(2)),
                "corners": (5, 0), "technical_source": "bzzoiro",
                "technical_licence": BZZOIRO_POLICY_VERSION}
    staged = [{**row(f"cc0-{d}", d, "A" if d % 2 else "B", "B" if d % 2 else "A", None),
               "archive_evidence": "CC0_SOURCE_REPORTED", "reported_score": [1, 0],
               "observed_at": None} for d in range(2, 23)]
    history = [existing, *staged]
    described = engine.cc0_descriptive_profile(history, "A", at(24), 20)
    assert described["publishable_prediction"] is False
    assert described["source_reported_matches"] == 21
    assert [described["windows"][str(n)]["matches"] for n in (5, 10, 20)] == [5, 10, 20]
    assert described["venue_windows"]["10"]["home"]["matches"] == 10
    assert described["venue_windows"]["10"]["away"]["matches"] == 10
    assert described["technical_windows"]["20"]["corners_for"]["average"] is None
    assert engine.profile(history, "A", at(24), True, 20)["coverage"]["eligible"] == 1
    assert engine.profile(history, "A", at(24), False, 20)["technical_windows"]["20"]["corners_for"]["average"] == 5
