"""V10.8 delta-append: extend the verified v72 base archive with newly
collected 2026-27 matches without ever touching existing R2 objects.

Inputs:
- the CURRENT verified base manifest in R2 (loaded and validated through the
  production Archive reader: SHA-256, fingerprint, licence, FINISHED, index),
- v108_delta/rows.parquet produced by scripts/v108_collect_missing.py.

Safety model (identical guarantees to v72_freeze, plus append-only R2):
- local writes are create-only ("xb"); an existing file must be byte-identical,
- R2 upload (optional, --upload) uses conditional PUT (If-None-Match="*") for
  NEW content-addressed keys only; a 412 with identical bytes is a no-op and
  a 412 with different bytes aborts the whole run. DELETE never exists here.
- unchanged league/season groups reuse their existing part objects verbatim;
  the manifest is published only after every part readback verifies.
- the full new package is re-validated locally through the production Archive
  reader before anything is uploaded.
- tr.1 2026-27 stays blocked; identity-receipt-less rows are rejected;
  missing technical data stays null.

Usage (from backend/):
  python scripts/v108_archive_append.py             # dry run (local package)
  python scripts/v108_archive_append.py --upload    # append-only R2 publish
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import json
import re
import sys
from urllib.parse import urlsplit

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

import pyarrow as pa
import pyarrow.parquet as pq

from app.archive.versioned_archive import PREFIX, Archive, digest, encode, fingerprint, require, scope
from app.jobs.v72_freeze import coverage
from app.storage.r2 import parquet_rows

BUCKET = "sdfgdsgdg"
DEFAULT_BASE_PIN = "fa8bed7ce653704d27a7f459d58debf2ccd61042269575ccb58a39ec9acdfe82"
DEFAULT_DELTA = BACKEND / "data" / "bzzoiro_bulk" / "v108_delta" / "rows.parquet"
DEFAULT_OUT = BACKEND / "data" / "bzzoiro_bulk" / "v108_release"
KEY = re.compile(r"v72/bzzoiro/[a-f0-9]{64}\.(?:parquet|json)")
IDS = ("home_provider_team_id", "away_provider_team_id")
SHARED = ("league", "season", "league_id", "provider_season", "home_team", "away_team",
          "home_score", "away_score", "kickoff_utc")


class Abort(RuntimeError):
    pass


def r2_client():
    import boto3
    from botocore.config import Config
    from app.core.config import get_settings
    cfg = get_settings()
    url = urlsplit(cfg.r2_endpoint or "")
    if (url.scheme != "https"
            or not re.fullmatch(r"[a-f0-9]{32}(?:\.(?:eu|fedramp))?\.r2\.cloudflarestorage\.com", url.netloc)
            or not cfg.r2_access_key_id or not cfg.r2_secret_access_key):
        raise Abort("R2_CONFIG_INVALID")
    return boto3.client("s3", region_name="auto", endpoint_url=cfg.r2_endpoint,
                        aws_access_key_id=cfg.r2_access_key_id,
                        aws_secret_access_key=cfg.r2_secret_access_key,
                        config=Config(connect_timeout=10, read_timeout=60,
                                      retries={"total_max_attempts": 2},
                                      s3={"addressing_style": "path"}))


def write_local(path: Path, data: bytes) -> None:
    """Create-only local write; an existing file must be byte-identical."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as out:
            out.write(data)
    except FileExistsError:
        require(path.read_bytes() == data)


def gate(row, now, reasons):
    """Fail-closed per-row gates mirroring v72_freeze.

    Licence scope is enforced by scope() (source_block + the approved
    Bzzoiro exception for tr.1 2026-27); no league-specific block lives here.
    """
    league, season = row.get("league"), row.get("season")
    mid = str(row.get("provider_match_id", ""))
    if not league or not season:
        reasons["scope"].append(mid)
        return False
    try:
        require(scope(league, season) == (str(row.get("league_id")), str(row.get("provider_season"))))
    except (ValueError, KeyError, TypeError):
        reasons["scope"].append(mid)
        return False
    if row.get("provider") != "bzzoiro" or row.get("source_licence") != "bzzoiro" or not mid.isdecimal():
        reasons["licence"].append(mid)
        return False
    if row.get("status") != "FINISHED":
        reasons["not_final"].append(mid)
        return False
    kickoff, observed = row.get("kickoff_utc"), row.get("observed_at")
    if not isinstance(kickoff, datetime) or not isinstance(observed, datetime) \
            or kickoff.tzinfo is None or observed.tzinfo is None \
            or not kickoff < observed <= now:
        reasons["evidence"].append(mid)
        return False
    if any(type(row.get(s + "_score")) is not int or row[s + "_score"] < 0 for s in ("home", "away")):
        reasons["evidence"].append(mid)
        return False
    if not all(type(row.get(k)) is int and row[k] > 0 for k in IDS) or row[IDS[0]] == row[IDS[1]]:
        reasons["identity"].append(mid)
        return False
    if not row.get("identity_receipt_sha256"):
        reasons["identity_proof"].append(mid)
        return False
    technical = row.get("technical_observed_at")
    if technical is None:
        technical = row.get("statistics_cache_observed_at")
    if isinstance(technical, str):
        try:
            technical = datetime.fromisoformat(technical)
        except ValueError:
            reasons["evidence"].append(mid)
            return False
    if technical is not None and (technical.tzinfo is None or technical > now):
        reasons["evidence"].append(mid)
        return False
    row["technical_observed_at"] = technical
    return True


def merge_group(existing, delta, reasons):
    """Return (merged_rows, added_count). Conflicts quarantine; fixture duplicates skip."""
    by_mid = {str(r["provider_match_id"]): r for r in existing}
    fixtures = {(r["home_team"], r["away_team"], r["kickoff_utc"]) for r in existing}
    merged, added = list(existing), 0
    seen_delta = set()
    for row in delta:
        mid = str(row["provider_match_id"])
        if mid in seen_delta:
            reasons["delta_duplicate"].append(mid)
            continue
        seen_delta.add(mid)
        old = by_mid.get(mid)
        if old is not None:
            if all(old.get(k) == row.get(k) for k in SHARED):
                reasons["already_archived"].append(mid)
            else:
                reasons["conflict"].append(mid)
            continue
        if (row["home_team"], row["away_team"], row["kickoff_utc"]) in fixtures:
            reasons["fixture_duplicate"].append(mid)
            continue
        merged.append(row)
        by_mid[mid] = row
        fixtures.add((row["home_team"], row["away_team"], row["kickoff_utc"]))
        added += 1
    return merged, added


def build_part(league, season, rows):
    rows = sorted(rows, key=lambda r: str(r["provider_match_id"]))
    buf = pa.BufferOutputStream()
    cols = sorted(set().union(*(r.keys() for r in rows)))
    pq.write_table(pa.table({k: [r.get(k) for r in rows] for k in cols}), buf)
    raw = buf.getvalue().to_pybytes()
    part = dict(key=PREFIX + digest(raw) + ".parquet", sha256=digest(raw), bytes=len(raw), rows=len(rows),
                league=league, season=season, license="bzzoiro", coverage=coverage(rows),
                updated=max(r["observed_at"] for r in rows).isoformat(),
                index=[[r["provider_match_id"], r["kickoff_utc"].isoformat()] for r in rows],
                teams=sorted({r[k] for r in rows for k in IDS}))
    return part, raw


def publish(client, new_objects, manifest_key, manifest_data, new_pin):
    """Append-only conditional publish. Existing keys are never modified."""
    uploaded, existing_same = [], []
    for part, raw in new_objects:
        key = part["key"]
        require(KEY.fullmatch(key))
        try:
            head = client.head_object(Bucket=BUCKET, Key=key)
        except Exception as exc:
            if getattr(exc, "response", {}).get("ResponseMetadata", {}).get("HTTPStatusCode") == 404:
                head = None  # new content-addressed key: proceed to conditional PUT
            else:
                raise
        if head is not None and head["ContentLength"] == part["bytes"]:
            stored = client.get_object(Bucket=BUCKET, Key=key)["Body"].read()
            if sha256(stored).hexdigest() == part["sha256"]:
                existing_same.append(key)
                continue
            raise Abort(f"OVERWRITE_FORBIDDEN_CONFLICT:{key}")
        try:
            client.put_object(Bucket=BUCKET, Key=key, Body=raw,
                              ContentType="application/vnd.apache.parquet",
                              Metadata={"sha256": part["sha256"]}, IfNoneMatch="*")
        except Exception as exc:
            if getattr(exc, "response", {}).get("ResponseMetadata", {}).get("HTTPStatusCode") == 412:
                stored = client.get_object(Bucket=BUCKET, Key=key)["Body"].read()
                if sha256(stored).hexdigest() == part["sha256"]:
                    existing_same.append(key)
                    continue
                raise Abort(f"OVERWRITE_FORBIDDEN_CONFLICT:{key}") from exc
            raise
        stored = client.get_object(Bucket=BUCKET, Key=key)["Body"].read()
        if len(stored) != part["bytes"] or sha256(stored).hexdigest() != part["sha256"]:
            raise Abort(f"READBACK_MISMATCH:{key}")
        uploaded.append(key)
    require(KEY.fullmatch(manifest_key))
    try:
        client.put_object(Bucket=BUCKET, Key=manifest_key, Body=manifest_data,
                          ContentType="application/json", Metadata={"sha256": sha256(manifest_data).hexdigest()},
                          IfNoneMatch="*")
    except Exception as exc:
        if getattr(exc, "response", {}).get("ResponseMetadata", {}).get("HTTPStatusCode") != 412:
            raise
        stored = client.get_object(Bucket=BUCKET, Key=manifest_key)["Body"].read()
        if stored != manifest_data:
            raise Abort("MANIFEST_CONFLICT") from exc
    stored = client.get_object(Bucket=BUCKET, Key=manifest_key)["Body"].read()
    if stored != manifest_data or sha256(stored).hexdigest() != new_pin:
        raise Abort("MANIFEST_READBACK_MISMATCH")
    return uploaded, existing_same


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-pin", default=DEFAULT_BASE_PIN)
    parser.add_argument("--delta", type=Path, default=DEFAULT_DELTA)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--upload", action="store_true", help="append-only conditional PUT of NEW keys")
    args = parser.parse_args()
    if not args.delta.exists():
        raise SystemExit(f"DELTA_MISSING: {args.delta} (run scripts/v108_collect_missing.py first)")
    now = datetime.now(timezone.utc)
    client = r2_client()
    raw_cache: dict[str, bytes] = {}

    def read_r2(key):
        body = client.get_object(Bucket=BUCKET, Key=key)["Body"].read()
        raw_cache[key] = body
        return body

    try:
        archive = Archive(read_r2, args.base_pin)
        groups, parts = {}, {}
        for i, part in enumerate(archive.parts):
            groups[(part["league"], part["season"])] = archive.partition(i)
            parts[(part["league"], part["season"])] = part
        delta_rows = parquet_rows(args.delta.read_bytes())
        reasons = defaultdict(list)
        pending = defaultdict(list)
        for row in delta_rows:
            if gate(row, now, reasons):
                pending[(row["league"], row["season"])].append(row)

        merged_by_group, new_objects, reused, added_total = {}, [], {}, 0
        for group in sorted(set(groups) | set(pending)):
            existing = groups.get(group, [])
            merged, added = merge_group(existing, pending.get(group, []), reasons)
            added_total += added
            if added == 0:
                merged_by_group[group] = existing
                reused[group] = parts[group]
                continue
            part, raw = build_part(*group, merged)
            merged_by_group[group] = merged
            new_objects.append((part, raw))

        part_list, flat = [], []
        for group in sorted(merged_by_group):
            if group in reused:
                part_list.append(reused[group])
            else:
                part_list.append(next(p for p, _ in new_objects if (p["league"], p["season"]) == group))
            flat.extend(merged_by_group[group])
        manifest = dict(schema="bzzoiro/v72", license="bzzoiro", parts=part_list, rows=len(flat),
                        fingerprint=fingerprint(part_list), coverage=coverage(flat))
        data = encode(manifest)
        pin = digest(data)

        out = args.out
        for part, raw in new_objects:
            write_local(out / part["key"], raw)
        for group, part in reused.items():
            write_local(out / part["key"], raw_cache[part["key"]])
        manifest_key = f"{PREFIX}{pin}.json"
        write_local(out / manifest_key, data)
        items = [dict(p, path=str(out / p["key"])) for p in part_list]
        items.append(dict(key=manifest_key, path=str(out / manifest_key), sha256=pin,
                          bytes=len(data), rows=len(flat), license="bzzoiro"))
        write_local(out / "plan.json", encode(items))
        write_local(out / "audit.json", encode(dict(
            base_pin=args.base_pin, delta_sha256=sha256(args.delta.read_bytes()).hexdigest(),
            delta_rows=len(delta_rows),
            existing_rows=sum(p["rows"] for p in archive.parts),
            reasons={k: sorted(set(v)) for k, v in reasons.items()}, added=added_total, new_pin=pin)))

        # Full local re-validation of the complete new package through the
        # production Archive reader (every part sha, index, licence, scope).
        reader = Archive(lambda k: (out / k).read_bytes(), pin)
        ids = [r["provider_match_id"] for i in range(len(part_list)) for r in reader.partition(i)]
        require(len(set(ids)) == len(ids) == len(flat))

        report = {
            "schema": "v108-append-1", "generated_at": now.isoformat(),
            "base_pin": args.base_pin, "new_pin": pin,
            "rows_before": sum(p["rows"] for p in archive.parts), "rows_after": len(flat),
            "added": added_total,
            "new_objects": [{"key": p["key"], "bytes": p["bytes"], "rows": p["rows"],
                             "league": p["league"], "season": p["season"]} for p, _ in new_objects],
            "reused_groups": len(reused),
            "reasons": {k: {"count": len(set(v)), "ids": sorted(set(v))[:80]} for k, v in reasons.items()},
            "coverage_after": manifest["coverage"],
            "uploaded": False,
        }
        (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        if args.upload:
            uploaded, existing_same = publish(client, new_objects, manifest_key, data, pin)
            report["uploaded"] = True
            report["uploaded_keys"] = uploaded
            report["existing_same_keys"] = existing_same
            # Post-upload: re-validate the LIVE package from R2 itself.
            live = Archive(lambda k: client.get_object(Bucket=BUCKET, Key=k)["Body"].read(), pin)
            live_ids = [r["provider_match_id"] for i in range(len(live.parts)) for r in live.partition(i)]
            require(len(set(live_ids)) == len(live_ids) == report["rows_after"])
            (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({k: report[k] for k in ("base_pin", "new_pin", "rows_before", "rows_after",
                                                  "added", "reused_groups", "uploaded")}, indent=2))
        for group in sorted(merged_by_group):
            if group in reused:
                continue
            print("REBUILT", group, len(merged_by_group[group]), "rows")
        for name, entries in report["reasons"].items():
            print("SKIP", name, entries["count"])
    finally:
        client.close()


if __name__ == "__main__":
    try:
        main()
    except Abort as exc:
        print("APPEND_ABORTED", exc)
        raise SystemExit(2)
