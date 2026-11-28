"""Account-wide Cloudflare R2 GraphQL free-tier monitor; no R2 object access/writes."""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import httpx

GRAPHQL = "https://api.cloudflare.com/client/v4/graphql"
FREE = {"storage": 10_000_000_000, "class_a": 1_000_000, "class_b": 10_000_000}
# Cloudflare Standard pricing only; an estimate, never an invoice.
RATES = {"storage": 0.015, "class_a": 4.50, "class_b": 0.36}
CLASS_A = frozenset(("ListBuckets", "PutBucket", "ListObjects", "ListObjectsV1",
    "ListObjectsV2", "PutObject", "CopyObject", "CompleteMultipartUpload",
    "CreateMultipartUpload", "LifecycleStorageTierTransition", "ListMultipartUploads",
    "UploadPart", "UploadPartCopy", "ListParts", "PutBucketEncryption",
    "PutBucketCors", "PutBucketLifecycleConfiguration"))
CLASS_B = frozenset(("HeadBucket", "HeadObject", "GetObject", "UsageSummary",
    "GetBucketEncryption", "GetBucketLocation", "GetBucketCors",
    "GetBucketLifecycleConfiguration"))
FREE_ACTIONS = frozenset(("DeleteObject", "DeleteObjects", "AbortMultipartUpload"))
QUERY = """
query R2Budget($accountTag: string!, $start: Time!, $end: Time!) {
 viewer {
  accounts(filter: {accountTag: $accountTag}) {
   r2OperationsAdaptiveGroups(limit: 10000, filter: {
    datetime_geq: $start, datetime_leq: $end
   }) { sum { requests } dimensions { actionType } }
   r2StorageAdaptiveGroups(limit: 10000, filter: {
    datetime_geq: $start, datetime_leq: $end
   }, orderBy: [datetime_DESC]) {
    max { payloadSize metadataSize }
    dimensions { bucketName datetime }
   }
  }
 }
}
"""


class AnalyticsUnavailable(ValueError):
    pass


def window(now: datetime) -> tuple[str, str]:
    if now.tzinfo is None or now.utcoffset() is None:
        raise AnalyticsUnavailable("AWARE_TIME_REQUIRED")
    now = now.astimezone(timezone.utc)
    first = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return (first.isoformat().replace("+00:00", "Z"),
            now.isoformat().replace("+00:00", "Z"))


def natural(value) -> int:
    if type(value) is not int or value < 0:
        raise AnalyticsUnavailable("INVALID_METRIC")
    return value


def level(percent: float) -> str:
    return ("EXCEEDED" if percent >= 100 else
            "CRITICAL" if percent >= 95 else
            "WARNING" if percent >= 80 else "OK")


def assess(payload: dict, now: datetime) -> dict:
    """Treat unknown/stale/missing values as errors, never as free usage."""
    try:
        if payload.get("errors"):
            raise AnalyticsUnavailable("GRAPHQL_ERROR")
        accounts = payload["data"]["viewer"]["accounts"]
        if len(accounts) != 1:
            raise AnalyticsUnavailable("ACCOUNT_DATA_UNAVAILABLE")
        ops = accounts[0]["r2OperationsAdaptiveGroups"]
        rows = accounts[0]["r2StorageAdaptiveGroups"]
    except (KeyError, TypeError, IndexError) as exc:
        raise AnalyticsUnavailable("INVALID_SCHEMA") from exc
    if not isinstance(ops, list) or not isinstance(rows, list) or not rows:
        raise AnalyticsUnavailable("METRICS_UNAVAILABLE")
    if len(ops) >= 10000 or len(rows) >= 10000:
        raise AnalyticsUnavailable("QUERY_LIMIT_REACHED")
    used_a = used_b = 0
    unknown = {}
    for op in ops:
        try:
            action = op["dimensions"]["actionType"]
            count = natural(op["sum"]["requests"])
        except (KeyError, TypeError) as exc:
            raise AnalyticsUnavailable("OPERATION_SCHEMA_ERROR") from exc
        if not isinstance(action, str):
            raise AnalyticsUnavailable("OPERATION_SCHEMA_ERROR")
        if action in CLASS_A:
            used_a += count
        elif action in CLASS_B:
            used_b += count
        elif action not in FREE_ACTIONS:
            unknown[action[:80]] = unknown.get(action[:80], 0) + count

    # Latest sample per bucket, across the entire R2 account. Adding all
    # snapshots would wildly overstate usage. Gauge != billed GB-month.
    buckets = {}
    for row in rows:
        try:
            dims = row["dimensions"]
            bucket = dims["bucketName"]
            at = datetime.fromisoformat(dims["datetime"].replace("Z", "+00:00"))
            size = natural(row["max"]["payloadSize"]) + natural(row["max"]["metadataSize"])
        except (KeyError, TypeError, AttributeError, ValueError) as exc:
            raise AnalyticsUnavailable("STORAGE_SCHEMA_ERROR") from exc
        if not isinstance(bucket, str) or not bucket or at.tzinfo is None:
            raise AnalyticsUnavailable("STORAGE_SCHEMA_ERROR")
        at = at.astimezone(timezone.utc)
        if at > now.astimezone(timezone.utc):
            raise AnalyticsUnavailable("FUTURE_STORAGE_METRIC")
        if bucket not in buckets or at > buckets[bucket][0]:
            buckets[bucket] = (at, size)
    if any((now.astimezone(timezone.utc) - at).total_seconds() > 172800
           for at, _ in buckets.values()):
        raise AnalyticsUnavailable("STALE_STORAGE_METRIC")

    samples = {"storage": sum(size for _, size in buckets.values()),
               "class_a": used_a, "class_b": used_b}
    metrics = {
        key: {"used": value, "free_tier": FREE[key],
              "percent": round(value / FREE[key] * 100, 2),
              "status": level(value / FREE[key] * 100)}
        for key, value in samples.items()
    }
    order = {"OK": 0, "WARNING": 1, "CRITICAL": 2, "EXCEEDED": 3}
    status = max((m["status"] for m in metrics.values()), key=order.get)
    if unknown and status == "OK":
        status = "REVIEW_UNKNOWN_ACTIONS"
    operations_overage = (max(0, used_a - FREE["class_a"]) / 1_000_000 * RATES["class_a"]
                         + max(0, used_b - FREE["class_b"]) / 1_000_000 * RATES["class_b"])
    storage_run_rate = max(0, samples["storage"] / 1_000_000_000 - 10) * RATES["storage"]
    start, end = window(now)
    return {
        "status": status, "observed_at_utc": end, "window_start_utc": start,
        "scope": "ACCOUNT_WIDE", "buckets_observed": len(buckets),
        "metrics": metrics, "unknown_actions": sorted(unknown),
        "rough_standard_usd_run_rate": (round(operations_overage + storage_run_rate, 4)
             if not unknown else None),
        "estimate_only": True,
        "note": "Storage is a latest-byte gauge, not accumulated GB-month. "
            "R2 Analytics can lag or aggregate; Infrequent Access, rounding, "
            "billing cycles and taxes are excluded. Cloudflare invoice wins. "
            "Alerts never disable R2."
    }


def check(account: str, token: str, now: datetime, client=None) -> dict:
    if not account or not token:
        raise AnalyticsUnavailable("CF_ANALYTICS_NOT_CONFIGURED")
    start, end = window(now)
    own = client is None
    client = client or httpx.Client(timeout=20)
    try:
        response = client.post(
            GRAPHQL,
            headers={"Authorization": "Bearer " + token,
                     "Content-Type": "application/json"},
            json={"query": QUERY, "variables": {
                "accountTag": account, "start": start, "end": end}},
        )
        response.raise_for_status()
        return assess(response.json(), now)
    except (httpx.HTTPError, ValueError) as exc:
        if isinstance(exc, AnalyticsUnavailable):
            raise
        raise AnalyticsUnavailable("GRAPHQL_REQUEST_FAILED") from exc
    finally:
        if own:
            client.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default="r2-budget-status.json")
    args = parser.parse_args(argv)
    now = datetime.now(timezone.utc)
    try:
        report = check(os.environ.get("CF_ACCOUNT_ID", ""),
                       os.environ.get("CF_ANALYTICS_TOKEN", ""), now)
    except AnalyticsUnavailable as exc:
        report = {"status": "UNKNOWN", "reason": str(exc),
                  "observed_at_utc": now.isoformat(), "estimate_only": True}
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                encoding="utf-8")
    print("R2_BUDGET_MONITOR " + report["status"])
    return 0 if report["status"] != "UNKNOWN" else 2


if __name__ == "__main__":
    raise SystemExit(main())
