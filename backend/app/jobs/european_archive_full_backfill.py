"""Plan and execute an approved, resumable R2 backfill using immutable daily partitions."""
from __future__ import annotations

import argparse
from datetime import date, datetime
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from app.jobs.european_archive_batch import MAX_BYTES, MAX_DAYS, MAX_MATCHES, plan_scope, read_inventory
from app.jobs.european_league_r2 import (
    BUCKET, LEAGUES, SEASONS, DownloadBudget, canonical, digest, download, publish_day, source_block, source_for,
)
from app.storage.r2 import R2ObjectStore, parquet_rows


class VerifiedReadCache:
    """Reuse immutable bodies during a run while refreshing each prefix listing."""

    def __init__(self, store):
        self.store = store
        self.heads = {}
        self.bodies = {}

    def __getattr__(self, name):
        if name not in ("bucket", "list_objects"):
            raise AttributeError(name)
        return getattr(self.store, name)

    def head_object(self, key):
        if key not in self.heads:
            info = self.store.head_object(key)
            if info is None:
                return None
            self.heads[key] = info
        return self.heads[key]

    def get_object(self, key):
        if key not in self.bodies:
            self.bodies[key] = self.store.get_object(key)
        return self.bodies[key]


def make_batches(parts):
    groups = {}
    for manifest, payload in parts:
        scope = (not bool(manifest["scores"]), manifest["league"], manifest["season"])
        day = date.fromisoformat(manifest["date"])
        size = len(payload) + len(canonical(manifest))
        count = manifest["row_count"]
        if not 0 < count <= MAX_MATCHES or size > MAX_BYTES:
            raise ValueError("DAY_EXCEEDS_BATCH_QUOTA")
        batches = groups.setdefault(scope, [])
        if (not batches or (day - date.fromisoformat(batches[-1]["start"])).days >= MAX_DAYS
                or batches[-1]["matches"] + count > MAX_MATCHES
                or batches[-1]["bytes"] + size > MAX_BYTES):
            batches.append({"league": scope[1], "season": scope[2], "start": str(day),
                            "end": str(day), "matches": 0, "scores": 0, "bytes": 0, "days": []})
        batch = batches[-1]
        batch["end"] = str(day)
        batch["matches"] += count
        batch["scores"] += manifest["scores"]
        batch["bytes"] += size
        batch["days"].append(manifest)
    return [batch for scope in sorted(groups) for batch in groups[scope]]


def prepare(store, *, binding, as_of, fetcher=None):
    if store.bucket != BUCKET:
        raise ValueError("R2_BUCKET_MISMATCH")
    reports, parts = [], {}
    budget = DownloadBudget(remaining_attempts=len(LEAGUES) * len(SEASONS))
    with httpx.Client(trust_env=False) as client:
        for league in LEAGUES:
            for season in SEASONS:
                if status := source_block(league, season):
                    reports.append({"league": league, "season": season, "status": status})
                    continue
                source = source_for(league, season)
                raw = fetcher(source) if fetcher else download(source, client, budget)
                report, planned = plan_scope(league, season, raw, store, start=None, end=None,
                                             max_matches=MAX_MATCHES, as_of=as_of)
                if (report["inventory"] != "VERIFIED" or report["blocked"]
                        or report.get("pilot", {}).get("status", "VERIFIED") != "VERIFIED"):
                    raise ValueError(f"INVENTORY_OR_SCORE_CONFLICT {league} {season}: "
                                     f"{report.get('audit_error') or report['blocked']}")
                if any(p["scores"] and p["date"] > str(as_of) for p, _ in planned):
                    raise ValueError(f"FUTURE_SOURCE_SCORE {league} {season}")
                reports.append(report)
                for manifest, payload in planned:
                    if any(row["regulation"] is None and row["status"] != "FIXTURE_ONLY"
                           for row in parquet_rows(payload)):
                        raise ValueError("INVALID_UNSCORED_FIXTURE")
                    parts[manifest["parquet_key"]] = (manifest, payload)

    batches = make_batches(parts.values())
    # Persist exact inputs and receipts so approval cannot authorize an expanded plan.
    manifest = {"schema": 1, "binding": binding, "as_of": str(as_of),
                "limits": {"matches": MAX_MATCHES, "calendar_days": MAX_DAYS, "bytes": MAX_BYTES},
                "scopes": [{k: v for k, v in report.items() if k not in ("batches", "approval")}
                           for report in reports], "batches": batches}
    return manifest, parts


def batch_day_rows(store, games, manifests):
    for manifest in manifests:
        info = store.head_object(manifest["parquet_key"])
        if (info is None or info.size != manifest["size"]
                or (info.metadata or {}).get("sha256") != manifest["sha256"]):
            raise ValueError("POST_PARQUET_RECEIPT_MISMATCH")
        actual = sorted((r for r in games if r["date"] == manifest["date"]), key=lambda row: row["id"])
        if (len(actual) != manifest["row_count"] or len({r["id"] for r in actual}) != len(actual)
                or sum(r["regulation"] is not None for r in actual) != manifest["scores"]
                or actual != parquet_rows(store.get_object(manifest["parquet_key"]))):
            raise ValueError("POST_API_READBACK_MISMATCH")
        key = f"{manifest['parquet_key'].split('/date=')[0]}/manifests/{manifest['date']}/{digest(canonical(manifest))}.json"
        receipt = store.head_object(key)
        if (receipt is None or receipt.size != len(canonical(manifest))
                or (receipt.metadata or {}).get("sha256") != digest(canonical(manifest))
                or store.get_object(key) != canonical(manifest)):
            raise ValueError("POST_MANIFEST_MISMATCH")


def execute(store, approved, *, binding, save, fetcher=None):
    if approved["schema"] != 1 or approved["binding"] != binding:
        raise ValueError("APPROVED_PLAN_BINDING_CHANGED")
    cache = VerifiedReadCache(store)
    as_of = date.fromisoformat(approved["as_of"])
    current, parts = prepare(cache, binding=binding, as_of=as_of, fetcher=fetcher)
    def source_pins(plan):
        return {(row["league"], row["season"]): (row.get("revision"), row.get("raw_sha256"), row.get("status"))
                for row in plan["scopes"]}
    if source_pins(current) != source_pins(approved):
        raise ValueError("SOURCE_CHANGED_AFTER_APPROVAL")
    allowed = {day["parquet_key"]: day for batch in approved["batches"] for day in batch["days"]}
    if any(allowed.get(key) != manifest for key, (manifest, _) in parts.items()):
        raise ValueError("INVENTORY_OR_SOURCE_CHANGED_AFTER_APPROVAL")

    scopes = {(row["league"], row["season"]): {
        "league": row["league"], "season": row["season"], "source_fixtures": row.get("fixtures"),
        "source_scores": row.get("scores"),
        "before": row.get("verified_r2"), "after": row.get("verified_r2"), "remaining": row.get("missing_r2"),
        "preexisting_skipped": row.get("skipped", 0), "resume_skipped": 0, "uploaded": 0,
        "uploaded_scores": 0, "status": row.get("status", "VERIFIED"),
    } for row in current["scopes"]}
    report = {"status": "RUNNING", "scopes": list(scopes.values()), "batches_verified": 0, "failed_batches": 0,
              "batches_planned": len(approved["batches"]), "manifest_sha256": digest(canonical(approved))}
    save(report)
    for index, batch in enumerate(approved["batches"], start=1):
        scope = (batch["league"], batch["season"])
        outcome = scopes[scope]
        try:
            source = source_for(*scope)
            if (not 0 <= (date.fromisoformat(batch["end"]) - date.fromisoformat(batch["start"])).days < MAX_DAYS
                    or not 0 < batch["matches"] <= MAX_MATCHES or batch["bytes"] > MAX_BYTES):
                raise ValueError("APPROVED_BATCH_QUOTA_MISMATCH")
            missing = [day for day in batch["days"] if day["parquet_key"] in parts]
            resumed = [day for day in batch["days"] if day["parquet_key"] not in parts]
            raw_sha = batch["days"][0]["raw_sha256"]
            if resumed:
                batch_day_rows(cache, read_inventory(cache, source, raw_sha), resumed)
            for day in missing:
                publish_day(store, *parts[day["parquet_key"]])
            games = read_inventory(cache, source, raw_sha)
            batch_day_rows(cache, games, batch["days"])
            added = sum(day["row_count"] for day in missing)
            outcome["uploaded"] += added
            outcome["uploaded_scores"] += sum(day["scores"] for day in missing)
            outcome["resume_skipped"] += sum(day["row_count"] for day in resumed)
            outcome["after"] = len(games)
            outcome["remaining"] -= added
            report["batches_verified"] += 1
            print(f"VERIFIED_BATCH {index}/{len(approved['batches'])} {scope} {batch['start']}–{batch['end']}", flush=True)
            save(report)
        except Exception as exc:
            report.update(status="FAILED", failed_batches=1, failed_batch=index, error=str(exc))
            save(report)
            return report

    try:
        final, remaining = prepare(store, binding=binding, as_of=as_of, fetcher=fetcher)
        if remaining:
            raise ValueError("POST_BACKFILL_HAS_MISSING_DAYS")
        for row in final["scopes"]:
            summary = scopes[row["league"], row["season"]]
            summary["after"] = row.get("verified_r2")
            summary["remaining"] = row.get("missing_r2")
        report["status"] = "VERIFIED"
    except Exception as exc:
        report.update(status="FAILED", error=str(exc))
    save(report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("plan", "approved-run"))
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    binding = {name: os.environ[name] for name in ("GITHUB_SHA", "GITHUB_RUN_ID")}
    store = R2ObjectStore()
    try:
        if args.mode == "plan":
            manifest, _ = prepare(store, binding=binding, as_of=datetime.now(ZoneInfo("Europe/Istanbul")).date())
            data = canonical(manifest)
            args.manifest.write_bytes(data)
            summary = {"sha256": digest(data), "batches": len(manifest["batches"]),
                       "matches": sum(b["matches"] for b in manifest["batches"]),
                       "scores": sum(b["scores"] for b in manifest["batches"]),
                       "verified_before": sum(s.get("verified_r2", 0) for s in manifest["scopes"])}
            args.output.write_bytes(canonical(summary))
            print("FULL_BACKFILL_PLAN", json.dumps(summary))
            return 0
        data = args.manifest.read_bytes()
        if os.environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch":
            raise ValueError("MANUAL_WORKFLOW_REQUIRED")
        if digest(data) != os.environ.get("APPROVED_MANIFEST_SHA"):
            raise ValueError("APPROVED_MANIFEST_DIGEST_MISMATCH")
        approved = json.loads(data)
        def save(report):
            tmp = args.output.with_suffix(".tmp")
            tmp.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            tmp.replace(args.output)
        try:
            report = execute(store, approved, binding=binding, save=save)
        except Exception as exc:
            save({"status": "BLOCKED", "failed_batches": 0, "error": str(exc)})
            raise
        print("FULL_BACKFILL_RESULT", json.dumps(report))
        return 0 if report["status"] == "VERIFIED" else 1
    finally:
        store.client.close()


if __name__ == "__main__":
    raise SystemExit(main())
