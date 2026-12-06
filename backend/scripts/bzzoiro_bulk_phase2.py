"""Resume the existing Bzzoiro Phase 2 data and checkpoints using authenticated GETs only."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import time

import httpx

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.providers.base import ProviderAuthError, ProviderRateLimited, ProviderUnavailable
from app.providers.bzzoiro import BzzoiroProvider
from app.storage.r2 import parquet_bytes, parquet_rows

ORIGIN = "https://sports.bzzoiro.com/api/v2/"
SAFE_LIMIT = 6000
METRICS = {
    "corners": ("home_corners", "away_corners"),
    "yellow_cards": ("home_yellow_cards", "away_yellow_cards"),
    "red_cards": ("home_red_cards", "away_red_cards"),
    "first_half_corners": ("first_half_home_corners", "first_half_away_corners"),
}
STAT_FIELDS = tuple(key for fields in METRICS.values() for key in fields)


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(path.suffix + ".tmp")
    pending.write_bytes(data)
    pending.replace(path)


def save(path, value):
    atomic(path, json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2).encode("utf-8"))


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


class Pause(RuntimeError):
    pass


class Budget:
    """Persist request reservations before wire I/O, including failed requests."""

    def __init__(self, path):
        self.path = path
        self.state = load(path)
        self.attempts = 0
        self.header_count = 0

    def request(self, request):
        if request.method != "GET" or not str(request.url).startswith(ORIGIN):
            raise Pause("UNEXPECTED_PROVIDER_REQUEST")
        today = datetime.now(timezone.utc).date().isoformat()
        if self.state["day"] != today:
            self.state = {"day": today, "used": 0, "attempts": 0}
        if self.state["used"] >= SAFE_LIMIT:
            raise Pause("DAILY_SAFE_LIMIT")
        if self.state.get("retry_at", 0) > time.time():
            raise Pause("RETRY_AFTER_PENDING")
        self.state["used"] += 1
        self.state["attempts"] += 1
        self.attempts += 1
        save(self.path, self.state)

    def response(self, response):
        remaining = re.search(r'^"football";r=(\d+);t=(\d+)$', response.headers.get("RateLimit", ""))
        ceiling = re.search(r'^"football";q=(\d+);w=86400$', response.headers.get("RateLimit-Policy", ""))
        if remaining and ceiling:
            self.header_count += 1
            self.state["used"] = max(self.state["used"], int(ceiling[1]) - int(remaining[1]))
            self.state["provider_remaining"] = int(remaining[1])
        if response.status_code == 429:
            response.read()
            raw = response.headers.get("Retry-After", "1")
            try:
                delay = max(1, int(raw))
            except ValueError:
                try:
                    delay = max(1, parsedate_to_datetime(raw).timestamp() - time.time())
                except (ValueError, TypeError):
                    delay = 60
            self.state["retry_at"] = time.time() + delay
            try:
                exhausted = response.json().get("code") == "taster_exhausted"
            except (ValueError, AttributeError):
                exhausted = False
            if exhausted or (remaining and int(remaining[1]) == 0):
                self.state["used"] = SAFE_LIMIT
                save(self.path, self.state)
                raise Pause("PROVIDER_QUOTA_EXHAUSTED")
        save(self.path, self.state)
        if response.is_success and not (remaining and ceiling):
            raise Pause("PROVIDER_QUOTA_HEADER_UNCONFIRMED")


def cache_file(cache, identifier):
    target = ORIGIN + f"events/{identifier}/stats/"
    key = sha256(json.dumps({"url": target, "params": {}}, sort_keys=True).encode()).hexdigest()
    return cache / f"{key}.json"


def event_index(cache):
    """Re-use Phase 1 list pages for referee IDs; do not call details per match."""
    index = {}
    for path in cache.glob("*.json"):
        try:
            body = load(path)
        except (OSError, ValueError):
            continue
        if not isinstance(body, dict):
            continue
        for item in body.get("results", []):
            if isinstance(item, dict) and {"home_team_id", "away_team_id", "referee_id", "id"} <= item.keys():
                key = str(item["id"])
                if key in index and item.get("referee_id") != index[key].get("referee_id"):
                    index[key] = {}  # conflicting provider identity stays unknown
                else:
                    index[key] = item
    return index


def enrich_statistics(row, payload, cached_at):
    if str(payload.get("event_id")) != str(row["provider_match_id"]):
        raise ValueError("STATISTICS_ID_MISMATCH")
    row.update(BzzoiroProvider.enrich_from_statistics({**row, **dict.fromkeys(STAT_FIELDS)}, payload))
    row["statistics_cache_observed_at"] = cached_at
    row["statistics_payload_sha256"] = sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def read_partition(path):
    rows = parquet_rows(path.read_bytes())
    ids = [row["provider_match_id"] for row in rows]
    if len(ids) != len(set(ids)) or not all(str(value).isdigit() for value in ids):
        raise ValueError("FIXTURE_ID_INVALID_OR_DUPLICATE")
    return rows


def coverage(rows):
    valid = lambda value: type(value) is int and value >= 0
    known = {metric: sum(all(valid(row.get(field)) for field in fields) for row in rows)
             for metric, fields in METRICS.items()}
    complete = sum(all(valid(row.get(field)) for field in STAT_FIELDS) and bool(row.get("referee_id") or row.get("referee")) for row in rows)
    return {"matches": len(rows), "final_score": sum(row["status"] == "FINISHED" and
             valid(row["home_score"]) and valid(row["away_score"]) for row in rows),
            **known, "referee": sum(bool(row.get("referee_id") or row.get("referee")) for row in rows),
            "complete": complete, "missing": len(rows)-complete,
            "coverage_percent": round(100 * complete / len(rows), 2) if rows else None,
            "statistics_checked": sum(bool(row.get("statistics_payload_sha256")) for row in rows)}


def enrich_partition(path, rows, cache, index, provider, budget, terminal, priority):
    changed = False
    try:
        for row in sorted(rows, key=lambda item: str(item["provider_match_id"]) not in priority):
            initial = dict(row)
            identifier = str(row["provider_match_id"])
            raw_event = index.get(identifier, {})
            row["referee_id"] = raw_event.get("referee_id") or row.get("referee_id")
            if identity := raw_event:
                row["home_provider_team_id"] = identity.get("home_team_id")
                row["away_provider_team_id"] = identity.get("away_team_id")
            cached = cache_file(cache, identifier)
            if provider and not cached.exists() and identifier not in terminal and not all(
                row.get(field) is not None for field in STAT_FIELDS
            ):
                try:
                    provider.get_event_statistics(identifier)
                except ProviderRateLimited as exc:
                    if budget.state["used"] >= SAFE_LIMIT:
                        raise Pause("DAILY_SAFE_LIMIT") from None
                    delay = max(1, budget.state.get("retry_at", 0) - time.time(), exc.retry_after or 1)
                    if delay > 60:
                        raise Pause("RETRY_AFTER_PENDING") from None
                    time.sleep(delay)
                    provider.get_event_statistics(identifier)
                except ProviderUnavailable as exc:
                    if "HTTP 404" not in str(exc):
                        raise Pause("TRANSIENT_PROVIDER_ERROR") from None
                    terminal[identifier] = {"status": "HTTP_404", "observed_at": datetime.now(timezone.utc).isoformat()}
                    save(path.parents[3] / "checkpoints" / "phase2-availability.json", terminal)
            if cached.exists():
                payload = load(cached)
                enrich_statistics(row, payload, datetime.fromtimestamp(cached.stat().st_mtime, timezone.utc).isoformat())
            else:
                for field in STAT_FIELDS:
                    # Earlier runs added incidents on top of team totals. Unproven values never graduate.
                    if not row.get("statistics_payload_sha256"):
                        row[field] = None
                row.setdefault("statistics_cache_observed_at", None)
                row.setdefault("statistics_payload_sha256", None)
            row.setdefault("home_provider_team_id", None)
            row.setdefault("away_provider_team_id", None)
            changed = changed or row != initial
        return None
    finally:
        if changed:
            payload = parquet_bytes(rows)
            assert len(parquet_rows(payload)) == len(rows)
            atomic(path, payload)


def manifest(root, files, attempts, stop, state):
    entries = []
    for path in files:
        rows = read_partition(path)
        entries.append({"league":path.parent.name.removeprefix("league="),
                        "season":path.parent.parent.name.removeprefix("season="),
                        "path":path.relative_to(root).as_posix(), "sha256":sha256(path.read_bytes()).hexdigest(),
                        "bytes":path.stat().st_size, **coverage(rows)})
    total = {name:sum(entry[name] for entry in entries) for name in (
        "matches", "final_score", *METRICS, "referee", "complete", "missing", "statistics_checked")}
    report = {"provider":"bzzoiro", "phase":"2", "stop":stop, "calls_this_run":attempts,
              "quota":state, "totals":total, "entries":entries}
    manifest_file = root / "phase2-manifest.json"
    save(manifest_file, report)
    atomic(manifest_file.with_suffix(".sha256"), (sha256(manifest_file.read_bytes()).hexdigest() + "\n").encode())
    target = root / "phase2-coverage.csv"
    with target.open("w",encoding="utf-8-sig",newline="") as output:
        writer = csv.DictWriter(output, fieldnames=list(entries[0]))
        writer.writeheader()
        writer.writerows(entries)
    return total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="Rebuild using saved source responses only.")
    parser.add_argument("--root", type=Path, default=BACKEND / "data/bzzoiro_bulk")
    parser.add_argument("--cache", type=Path, default=BACKEND / ".cache/bzzoiro")
    args = parser.parse_args()
    files = sorted((args.root / "archive").rglob("data.parquet"),
                   key=lambda path: (path.parent.parent.name, path.parent.name), reverse=True)
    if len(files) != 21:
        raise SystemExit("EXPECTED_21_PARTITIONS")
    fixtures = [row["provider_match_id"] for path in files for row in read_partition(path)]
    if len(fixtures) != len(set(fixtures)):
        raise SystemExit("GLOBAL_PROVIDER_MATCH_ID_DUPLICATE")
    index = event_index(args.cache)
    legacy = [load(path) for path in (args.root / "checkpoints/phase2").glob("*.json")]
    for match in legacy:
        if match.get("enriched") is True and not cache_file(args.cache, match["match_id"]).exists():
            raise SystemExit("LEGACY_CHECKPOINT_MISSING_SOURCE_CACHE")
    provider = client = budget = None
    terminal_path = args.root / "checkpoints/phase2-availability.json"
    terminal = load(terminal_path) if terminal_path.exists() else {}
    stop = "OFFLINE_REPLAY" if args.offline else "INPUT_EXHAUSTED"
    try:
        if not args.offline:
            budget = Budget(args.root / "checkpoints/phase2-quota.json")
            client = httpx.Client(timeout=15, follow_redirects=False, trust_env=False,
                                  event_hooks={"request":[budget.request], "response":[budget.response]})
            provider = BzzoiroProvider(base_url=ORIGIN, client=client, cache_dir=args.cache,
                                       daily_request_limit=SAFE_LIMIT, requests_per_minute=60)
        for path in files:
            rows = read_partition(path)
            season = path.parent.parent.name.removeprefix("season=")
            league = path.parent.name.removeprefix("league=")
            evidence = args.root / "archive-preflight" / league / season / "matching.json"
            priority = {item["provider_match_id"] for item in load(evidence) if item["status"] == "EXACT"} \
                if provider and evidence.exists() else set()
            enrich_partition(path, rows, args.cache, index, provider, budget, terminal, priority)
            print(path.parent.parent.name, path.parent.name, coverage(rows), flush=True)
    except (Pause, ProviderAuthError, ProviderRateLimited) as exc:
        stop = str(exc) if isinstance(exc, Pause) else exc.code
        # A stop can occur before older partitions have replayed their existing cache.
        # Finish the local coverage inventory without making another provider request.
        for path in files:
            enrich_partition(path, read_partition(path), args.cache, index, None, None, terminal, set())
    finally:
        if client:
            client.close()
        count = budget.attempts if budget else 0
        print("PHASE2", stop, "CALLS", count,
              manifest(args.root, files, count, stop, budget.state if budget else None), flush=True)


if __name__ == "__main__":
    main()
