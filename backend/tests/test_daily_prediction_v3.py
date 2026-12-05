from dataclasses import replace
from datetime import datetime, timedelta
from io import StringIO
from types import SimpleNamespace

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient

from app.analysis import daily_prediction as model
from app.analysis.r2_match_analysis import ISTANBUL, deduplicate
from app.api import daily_prediction as api, r2_match_analysis as archive
from app.main import app
from migrations.controlled import daily_prediction_v3 as migration
from test_bundesliga_r2_archive import setup_archive
from test_r2_match_analysis import at

BASE = "/api/v1/analysis/v3"
SCOPE = {"league": "de.bl1", "season": "2024-2025"}


def rows_for(target_day):
    target = {"id": "target", "home_team": "Bayern", "away_team": "Dortmund",
              "date": target_day.isoformat(), "regulation": None, "observed_at": None}
    rows = []
    for offset in range(2, 38):
        day = target_day - timedelta(days=offset)
        rows.append({**target, "id": str(offset), "date": day.isoformat(),
                     "observed_at": datetime.combine(day, datetime.min.time(), ISTANBUL) + timedelta(hours=23),
                     "regulation": [2, 1]})
    return rows, target


def test_poisson_probabilities_sum_to_one_and_percent_units_total_100():
    for home, away in ((.05, 6), (.05, .05), (6, 6), (1.8, 1.2)):
        market = model.market_probabilities(home, away)
        assert model.valid_markets(market)
        assert all(round(sum(values.values()), 8) == 100 for values in model.percent_markets(market).values())
    assert model.market_probabilities(1, 1)["BTTS"]["YES"] == pytest.approx(.3995764)


def test_metrics_known_values_and_calibration_bins():
    report = model.summarize([({"YES": .8, "NO": .2}, "YES"), ({"YES": .4, "NO": .6}, "YES")])
    assert report["accuracy"] == .5
    assert report["brier"] == pytest.approx(.4)
    assert report["log_loss"] == pytest.approx(.5697171416)
    assert sum(bin["n"] for bin in report["calibration"]) == 4


def test_holdout_and_point_in_time_publication_cannot_include_target_or_future_data():
    cutoff = at(20)
    rows, fixture = rows_for(cutoff.date())
    fixture = {**fixture, "regulation": (2, 1)}
    other = {**rows[0], "id": "held-out-other"}
    late = {**rows[1], "id": "late", "observed_at": at(20, 11)}
    future = {**rows[2], "id": "future", "date": "2025-01-21"}
    all_rows = [*rows, other, late, future, fixture]
    history = model.known_before(rows, fixture, cutoff, require_evidence=True)
    _, means = model.fit(history, fixture)
    receipt = {"match_id": "target", "kickoff": at(20, 20), "published_at": at(20, 10),
               "cutoff": cutoff, "version": model.VERSION, "training_ids": [r["id"] for r in history],
               "probabilities": model.market_probabilities(*means)}
    args = {"targets": ["target", "held-out-other"]}
    result = model.evaluate(all_rows, **args, publications=[receipt])
    assert result["evaluated"] == 1 and result["excluded"] == {"MISSING_PREMATCH_PUBLICATION": 1}
    assert result["metrics"]["1X2"]["accuracy"] == 1
    duplicate = model.evaluate(all_rows, **args, publications=[receipt, receipt])
    assert duplicate["excluded"]["DUPLICATE_PUBLICATION"] == 1
    for change, reason in [
        ({"training_ids": [*receipt["training_ids"], "held-out-other"]}, "UNVERIFIED_TRAINING_SCOPE"),
        ({"published_at": at(20, 21)}, "INSUFFICIENT_TEMPORAL_EVIDENCE"),
        ({"kickoff": None}, "INSUFFICIENT_TEMPORAL_EVIDENCE"),
    ]:
        rejected = model.evaluate(all_rows, **args, publications=[{**receipt, **change}])
        assert rejected["status"] == "NOT_EVALUABLE" and rejected["excluded"][reason] == 1
    with pytest.raises(ValueError, match="ARCHIVE_MATCH_ID_CONFLICT"):
        deduplicate([fixture, {**fixture, "date": "2025-01-21"}])


def test_api_daily_canonical_match_probabilities_and_license(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return at(19, 20)

    monkeypatch.setattr(api, "datetime", Clock)
    rows, target = rows_for(at(20).date())
    monkeypatch.setattr(api, "load", lambda *_: deduplicate([*rows, target]))
    query = {**SCOPE, "day": target["date"], "match_id": "target",
             "home_team": " ＢＡＹＥＲＮ ", "away_team": "dortmund"}
    client = TestClient(app)
    daily = client.get(f"{BASE}/daily-match", params=query).json()
    assert daily["match"]["home_team"] == "Bayern" and daily["match"]["kickoff_time"] is None
    assert daily["teams"][0]["windows"]["10"]["matches"] == 10
    result = client.get(f"{BASE}/probabilities", params=query).json()
    assert result["status"] == "MODEL_NOT_CALIBRATED" and result["publication_status"] == "UNPUBLISHED"
    assert "probabilities" not in result
    assert result["sample_size"] == {"league": 36, "home": 10, "away": 10}
    historical = client.get(f"{BASE}/probabilities", params={**query, "mode": "historical"}).json()
    assert historical["status"] == "INSUFFICIENT_TEMPORAL_EVIDENCE" and "probabilities" not in historical
    assert client.get(f"{BASE}/daily-match", params={**query, "match_id": "unknown"}).status_code == 404
    assert client.get(f"{BASE}/daily-match", params={**query, "day": "2026-05-01"}).status_code == 422
    assert client.get(f"{BASE}/model-evaluation", params=SCOPE).json()["status"] == "NOT_EVALUABLE"
    license_error = client.get(f"{BASE}/model-evaluation", params={"league": "tr.1", "season": "2026-2027"})
    assert license_error.json()["detail"] == "BLOCKED_SOURCE_LICENSE"
    monkeypatch.setattr(api, "load", lambda *_: [target])
    assert client.get(f"{BASE}/probabilities", params=query).json()["status"] == "INSUFFICIENT_DATA"


def test_manifest_or_sha_failure_returns_503(monkeypatch):
    store, receipt = setup_archive(monkeypatch)
    store.client = SimpleNamespace(close=lambda: None)
    head = store.head_object
    monkeypatch.setattr(store, "head_object", lambda key: replace(info, last_modified=at(10))
                        if (info := head(key)) else None)
    monkeypatch.setattr(archive, "R2ObjectStore", lambda **_: store)
    client = TestClient(app)
    request = {**SCOPE, "day": "2024-11-02", "home_team": "Union", "away_team": "Leipzig"}
    assert client.get(f"{BASE}/daily-match", params=request).status_code == 200
    store.put_object(receipt["key"], b"corrupt", content_type="application/octet-stream")
    assert client.get(f"{BASE}/daily-match", params=request).status_code == 503


def test_staged_migration_compiles_without_database_connection():
    sql = StringIO()
    context = MigrationContext.configure(dialect_name="postgresql", opts={"as_sql": True, "output_buffer": sql})
    with Operations.context(context):
        migration.upgrade()
        migration.downgrade()
    assert "CREATE TABLE daily_prediction_v3_ledger" in sql.getvalue()
    assert "published_at < kickoff" in sql.getvalue()
    assert "PRIMARY KEY (league, season, match_id, model_version)" in sql.getvalue()
    assert "DROP TABLE daily_prediction_v3_ledger" in sql.getvalue()


def test_historical_backtest_separates_retrospective_from_observed_before_kickoff():
    cutoff = at(20)
    history, target = rows_for(cutoff.date())
    audit_at = at(27)
    late = [{**row, "league": "de.bl1", "observed_at": at(21)} for row in history]
    target = {**target, "league": "de.bl1", "regulation": [2, 1], "observed_at": at(21)}
    result = model.historical_backtest(late, [target], as_of=audit_at)
    assert result["evaluated"] == 0 and result["models"][model.VERSION] == {}
    retrospective = model.historical_backtest(late, [target], as_of=audit_at,
                                               require_prematch_observations=False)
    assert retrospective["evaluated"] == retrospective["retrospective_only"] == 1
    for comparator in ("league_poisson", "elo", model.VERSION):
        assert retrospective["models"][comparator]["1X2"]["n"] == 1
    assert set(retrospective["models"]["elo"]) == {"1X2"}
    assert model.historical_backtest([{**row, "observed_at": None} for row in late], [target],
                                     as_of=audit_at, require_prematch_observations=False)["evaluated"] == 0
    with pytest.raises(ValueError, match="BACKTEST_SCOPE_NOT_CHRONOLOGICAL"):
        model.historical_backtest([*late, {**target, "id": "future", "date": "2025-01-22"}],
                                  [target], as_of=audit_at, require_prematch_observations=False)
