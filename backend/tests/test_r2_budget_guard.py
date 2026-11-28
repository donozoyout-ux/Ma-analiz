"""No network/R2 access: deterministic free-tier guard regression tests."""
from datetime import datetime, timedelta, timezone

import pytest

from app.jobs.r2_budget_guard import (
    AnalyticsUnavailable, assess, check, window,
)


NOW = datetime(2026, 11, 29, 10, tzinfo=timezone.utc)


def fixture(*, size=3_000_000_000, a=100, b=200, action=None, stamp=None):
    ops = [
        {"dimensions": {"actionType": "PutObject"}, "sum": {"requests": a}},
        {"dimensions": {"actionType": "GetObject"}, "sum": {"requests": b}},
    ]
    if action:
        ops.append({"dimensions": {"actionType": action}, "sum": {"requests": 12}})
    return {"data": {"viewer": {"accounts": [{
        "r2OperationsAdaptiveGroups": ops,
        "r2StorageAdaptiveGroups": [
            {"dimensions": {"bucketName": "one", "datetime": stamp or NOW.isoformat()},
             "max": {"payloadSize": size, "metadataSize": 0}},
            {"dimensions": {"bucketName": "two", "datetime": NOW.isoformat()},
             "max": {"payloadSize": 500, "metadataSize": 40}},
        ],
    }]}}}


def test_account_wide_usage_and_latest_bucket_snapshot_not_sum():
    f = fixture()
    f["data"]["viewer"]["accounts"][0]["r2StorageAdaptiveGroups"].append({
        "dimensions": {"bucketName": "one",
                       "datetime": (NOW - timedelta(days=1)).isoformat()},
        "max": {"payloadSize": 8_000_000_000, "metadataSize": 0},
    })
    report = assess(f, NOW)
    assert report["status"] == "OK"
    assert report["metrics"]["storage"]["used"] == 3_000_000_540
    assert report["buckets_observed"] == 2
    assert report["metrics"]["class_a"]["used"] == 100
    assert report["metrics"]["class_b"]["used"] == 200
    assert report["rough_standard_usd_run_rate"] == 0


@pytest.mark.parametrize("percent,status", [
    (79, "OK"), (80, "WARNING"), (95, "CRITICAL"), (101, "EXCEEDED")])
def test_free_storage_quota_thresholds(percent, status):
    f = fixture(size=percent * 100_000_000)
    assert assess(f, NOW)["status"] == status


def test_operation_warning_even_if_storage_small():
    f = fixture(a=800_000, b=9_500_000)
    report = assess(f, NOW)
    assert report["status"] == "CRITICAL"
    assert report["metrics"]["class_a"]["status"] == "WARNING"
    assert report["metrics"]["class_b"]["status"] == "CRITICAL"


def test_unknown_actions_are_not_mistaken_for_free_tier():
    report = assess(fixture(action="NEW_PAID_ACTION"), NOW)
    assert report["status"] == "REVIEW_UNKNOWN_ACTIONS"
    assert report["rough_standard_usd_run_rate"] is None
    assert report["unknown_actions"] == ["NEW_PAID_ACTION"]


def test_missing_or_stale_data_fails_closed():
    f = fixture()
    f["data"]["viewer"]["accounts"][0]["r2StorageAdaptiveGroups"] = []
    with pytest.raises(AnalyticsUnavailable, match="METRICS_UNAVAILABLE"):
        assess(f, NOW)
    with pytest.raises(AnalyticsUnavailable, match="STALE_STORAGE_METRIC"):
        assess(fixture(stamp=(NOW - timedelta(days=3)).isoformat()), NOW)


def test_graphql_error_and_truncation_do_not_report_zero():
    with pytest.raises(AnalyticsUnavailable, match="GRAPHQL_ERROR"):
        assess({"errors": [{"message": "redacted"}]}, NOW)
    f = fixture()
    f["data"]["viewer"]["accounts"][0]["r2OperationsAdaptiveGroups"] *= 5000
    with pytest.raises(AnalyticsUnavailable, match="QUERY_LIMIT_REACHED"):
        assess(f, NOW)


def test_month_window_is_utc_and_bounded():
    start, end = window(NOW)
    assert start == "2026-11-01T00:00:00Z"
    assert end == "2026-11-29T10:00:00Z"
    with pytest.raises(AnalyticsUnavailable, match="AWARE_TIME_REQUIRED"):
        window(datetime(2026, 11, 29))


class FakeResponse:
    def raise_for_status(self):
        pass

    def json(self):
        return fixture()


class FakeClient:
    def __init__(self):
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return FakeResponse()


def test_analytics_only_post_and_secret_not_in_report():
    client = FakeClient()
    report = check("account-only", "secret-do-not-print", NOW, client=client)
    assert report["status"] == "OK"
    assert "secret-do-not-print" not in str(report)
    assert len(client.calls) == 1
    url, kwargs = client.calls[0]
    assert url == "https://api.cloudflare.com/client/v4/graphql"
    assert kwargs["json"]["variables"]["accountTag"] == "account-only"
    assert kwargs["json"]["variables"]["start"] == "2026-11-01T00:00:00Z"


def test_missing_credentials_no_network():
    with pytest.raises(AnalyticsUnavailable, match="NOT_CONFIGURED"):
        check("", "", NOW)
