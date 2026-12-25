"""V10.9 READ-ONLY backtest experiment (issue #201 follow-up, 2026-12-23).

Feeds the verified v72 archive's finished matches through the EXACT production
coupon engine (app.api.coupon_models.forecast -> app.analysis.v9 assess/simulate)
with a leak-free cutoff per match, then scores predictions against the recorded
results. The goal is feedback for improving the analysis, not publication.

Hard guarantees:
- R2: GET only (validated Archive reader: SHA-256, fingerprint, licence, index).
  Never PUT/DELETE. No signed ledger, tracking report or coupon state is touched:
  live records keep ingesting ONLY live predictions; this experiment is separate.
- Deterministic: simulate() is seeded by the match UUID, so every number here is
  reproducible from the same pin + code.
- Missing data stays missing; it is never written as zero.

Scoring mirrors ops/v107.py (ranking + result): the primary pick is the
highest-percent market among 1X2 / OVER_2_5 / BTTS; alternatives follow.
OVER_1_5 / OVER_3_5 are reported as engine-available secondary markets only.

Usage (from backend/):
  python scripts/v109_backtest.py --tag my-run [--season 2026-2027]
      [--league en.pl ...] [--max-targets N] [--workers N] [--pin <64hex>]
Writes reports/V10.9_BACKTEST_<tag>.{json,md} in the repository root.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date, datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
ROOT = BACKEND.parent

IST = ZoneInfo("Europe/Istanbul")
BUCKET = "sdfgdsgdg"
DEFAULT_PIN = "ad38d742fc3a898a280a3f472f65e35d0fe2bab48cbefc7d442abffd46ead242"
MARKETS_1X2 = ("HOME", "DRAW", "AWAY")


class BacktestAborted(RuntimeError):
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
        raise BacktestAborted("R2_CONFIG_INVALID")
    return boto3.client("s3", region_name="auto", endpoint_url=cfg.r2_endpoint,
                        aws_access_key_id=cfg.r2_access_key_id,
                        aws_secret_access_key=cfg.r2_secret_access_key,
                        config=Config(connect_timeout=10, read_timeout=60,
                                      retries={"total_max_attempts": 2},
                                      s3={"addressing_style": "path"}))


def read_r2(client, key):
    obj = client.get_object(Bucket=BUCKET, Key=key)
    with obj["Body"] as stream:
        return stream.read()


def targets(archive, season=None, leagues=None, limit=None):
    """One target per verified finished archive row, in part order."""
    from app.api.cup_fixture_display import match_id
    from app.analysis.v9 import pair
    out, skipped = [], 0
    for i, part in enumerate(archive.parts):
        if season and part["season"] != season:
            skipped += part["rows"]
            continue
        if leagues and part["league"] not in leagues:
            skipped += part["rows"]
            continue
        for row in archive.partition(i):
            score = pair(row.get("home_score"), row.get("away_score"))
            if score is None:
                skipped += 1
                continue
            day = row["kickoff_utc"].astimezone(IST).date().isoformat()
            out.append(dict(uid=match_id(str(row["provider_match_id"])), league=part["league"],
                            season=part["season"], day=day, home_id=row["home_provider_team_id"],
                            away_id=row["away_provider_team_id"], score=score))
            if limit and len(out) >= limit:
                return out, skipped
    return out, skipped


def market_choices(sim):
    """Byte-for-byte the ops/v107.py ranking() simulation branch."""
    nums = [*sim["outcomes"], sim["over25"], sim["btts"]]
    *values, over, btts = [(x + 50) // 100 for x in nums]
    return sorted([dict(market=k, index=v.index(max(v)), percent=max(v)) for k, v in
                   (("1X2", values), ("OVER_2_5", [100 - over, over]), ("BTTS", [100 - btts, btts]))],
                  key=lambda r: -r["percent"])


def actuals(h, a):
    return {"1X2": 0 if h > a else 1 if h == a else 2, "OVER_2_5": int(h + a > 2),
            "BTTS": int(h > 0 and a > 0), "OVER_1_5": int(h + a > 1), "OVER_3_5": int(h + a > 3)}


def brier(prob, hit):
    """Binary Brier with prob = P(event); hit in {0,1}. Lower is better (0 perfect)."""
    return (prob - hit) ** 2


def empty():
    return dict(targets=0, scored=0, ineligible=0, no_simulation=0, errors=0,
                primary_hits=0, primary_miss=0, confidence_sum=0,
                market_n={m: 0 for m in ("1X2", "OVER_2_5", "BTTS", "OVER_1_5", "OVER_3_5")},
                market_hits={m: 0 for m in ("1X2", "OVER_2_5", "BTTS", "OVER_1_5", "OVER_3_5")},
                brier_sum={"1X2": 0.0, "OVER_2_5": 0.0, "BTTS": 0.0}, brier_n={m: 0 for m in ("1X2", "OVER_2_5", "BTTS")})


def merge(total, part):
    for key in ("targets", "scored", "ineligible", "no_simulation", "errors",
                "primary_hits", "primary_miss", "confidence_sum"):
        total[key] += part[key]
    for key in ("market_n", "market_hits", "brier_n"):
        for m, v in part[key].items():
            total[key][m] += v
    for key in ("brier_sum",):
        for m, v in part[key].items():
            total[key][m] += v
    return total


def rate(hits, n):
    return round(100 * hits / n, 1) if n else None


def score_one(target, forecast):
    result = forecast(target["uid"], target["league"], target["day"], target["home_id"], target["away_id"])
    out = empty()
    out["targets"] = 1
    record = None
    if result is None:
        out["ineligible"] = 1
        return out, None
    sim = result.get("simulation")
    if not sim or sim.get("trials") != 10000 or sum(sim.get("outcomes", [])) != 10000:
        out["no_simulation"] = 1
        return out, None
    h, a = target["score"]
    actual = actuals(h, a)
    choices = market_choices(sim)
    primary = choices[0]
    won = actual[primary["market"]] == primary["index"]
    out["scored"] = 1
    out["primary_hits" if won else "primary_miss"] += 1
    out["confidence_sum"] += primary["percent"]
    # Per-match feedback record (offline improvement loop; never published).
    record = dict(uid=target["uid"], lg=target["league"], sn=target["season"], d=target["day"],
                  h=h, a=a, p1x2=list(sim["outcomes"]), p25=sim["over25"], pbtts=sim["btts"],
                  p15=sim["over15"], p35=sim["over35"],
                  pick=f'{primary["market"]}:{primary["index"]}', conf=primary["percent"], won=won,
                  sample=result.get("sample"))
    # Per-market top picks (what a bettor following each market's favorite would win).
    for choice in choices:
        market = choice["market"]
        out["market_n"][market] += 1
        out["market_hits"][market] += int(actual[market] == choice["index"])
    # Engine-available secondary markets (not used by the live coupon ranking).
    for market, count in (("OVER_1_5", sim["over15"]), ("OVER_3_5", sim["over35"])):
        index = 1 if count * 2 > 10000 else 0
        out["market_n"][market] += 1
        out["market_hits"][market] += int(actual[market] == index)
    # Calibration: raw engine probabilities (not the rounded percents).
    p1x2 = [c / 10000 for c in sim["outcomes"]]
    out["brier_sum"]["1X2"] += sum((p - float(actual["1X2"] == i)) ** 2 for i, p in enumerate(p1x2))
    out["brier_n"]["1X2"] += 1
    p_over, p_btts = sim["over25"] / 10000, sim["btts"] / 10000
    out["brier_sum"]["OVER_2_5"] += brier(p_over, actual["OVER_2_5"])
    out["brier_n"]["OVER_2_5"] += 1
    out["brier_sum"]["BTTS"] += brier(p_btts, actual["BTTS"])
    out["brier_n"]["BTTS"] += 1
    return out, record


def run_chunk(payload):
    """Worker entry: score every target of one (league, season) part."""
    os.environ["MA_ANALIZ_V72_MANIFEST_SHA"] = payload["pin"]
    from app.api.coupon_models import forecast
    by_key = defaultdict(empty)
    records = []
    done = 0
    for target in payload["targets"]:
        try:
            part, record = score_one(target, forecast)
        except Exception:
            part, record = empty(), None
            part["targets"], part["errors"] = 1, 1
        if record is not None:
            records.append(record)
        for group in (by_key["overall"], by_key[f"league:{target['league']}"],
                      by_key[f"season:{target['season']}"], by_key[f"month:{target['day'][:7]}"]):
            merge(group, part)
        done += 1
        if done % 250 == 0:
            print(f"  ...{payload['part']} {done}/{len(payload['targets'])}", flush=True)
    return dict(part=payload["part"], groups={k: v for k, v in by_key.items()},
                records=records, done=done)


def combine(results):
    total = defaultdict(empty)
    for result in results:
        for key, part in result["groups"].items():
            merge(total[key], part)
    return total


def render(doc, tag):
    overall = doc["groups"]["overall"]
    scored = overall["scored"]
    lines = [
        f"# V10.9 backtest — {tag}",
        "",
        f"- Pin: `{doc['pin']}` (verified v72 archive, GET only)",
        f"- Ran: {doc['ran_at']} — deterministic (simulate seeded by match UUID)",
        f"- Engine: production `coupon_models.forecast` (leak-free: only games with day < match day)",
        f"- Scoring: ops/v107.py ranking()/result() mirror. Live records were NOT touched.",
        "",
        "## Funnel",
        "",
        f"- Archive targets: {overall['targets']}",
        f"- Eligible + simulated: {scored}",
        f"- Ineligible (<5 prior team matches): {overall['ineligible']}",
        f"- No simulation / errors: {overall['no_simulation'] + overall['errors']}",
        "",
        "## Headline: primary pick (highest-percent market)",
        "",
        f"- **HIT: {overall['primary_hits']} / {scored} = {rate(overall['primary_hits'], scored)}%**",
        f"- Miss: {overall['primary_miss']}",
        f"- Mean confidence of primary picks: {round(overall['confidence_sum']/scored,1) if scored else None}%",
        "",
        "## Per market (top pick per match, every market)",
        "",
        "| Market | Hits | n | Rate | Brier |",
        "|---|---|---|---|---|",
    ]
    for m in ("1X2", "OVER_2_5", "BTTS", "OVER_1_5", "OVER_3_5"):
        n = overall["market_n"][m]
        hits = overall["market_hits"][m]
        brier_v = (round(overall["brier_sum"][m] / overall["brier_n"][m], 4)
                   if overall["brier_n"].get(m) else None)
        lines.append(f"| {m} | {hits} | {n} | {rate(hits, n)}% | {brier_v if brier_v is not None else '—'} |")
    lines += ["", "OVER_1_5 / OVER_3_5 are engine-available but not used by the live coupon ranking.", ""]
    for title, prefix in (("## By league", "league:"), ("## By season", "season:"), ("## By month", "month:")):
        rows = [(k.split(":", 1)[1], v) for k, v in doc["groups"].items() if k.startswith(prefix)]
        rows.sort(key=lambda r: -r[1]["scored"])
        lines += [title, "", "| Key | Scored | Primary hits | Rate |", "|---|---|---|---|"]
        for key, group in rows:
            if group["scored"] < 10:
                continue
            lines.append(f"| {key} | {group['scored']} | {group['primary_hits']} | {rate(group['primary_hits'], group['scored'])}% |")
        lines.append("")
    small = [k for k, v in doc["groups"].items() if v["scored"] and v["scored"] < 10 and k != "overall"]
    if small:
        lines.append(f"({len(small)} groups with <10 scored matches omitted from tables; full data in JSON.)")
        lines.append("")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pin", default=os.getenv("MA_ANALIZ_V72_MANIFEST_SHA") or DEFAULT_PIN)
    parser.add_argument("--season", default=None, help="e.g. 2026-2027 (default: all parts)")
    parser.add_argument("--league", action="append", default=None)
    parser.add_argument("--tag", default=None)
    parser.add_argument("--max-targets", type=int, default=None)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--out-dir", default=str(ROOT / "reports"))
    args = parser.parse_args()
    if not re.fullmatch(r"[a-f0-9]{64}", args.pin):
        raise SystemExit("PIN_MUST_BE_64_HEX")
    tag = args.tag or f"{args.pin[:8]}-{date.today().isoformat()}"
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,60}", tag):
        raise SystemExit("BAD_TAG")
    os.environ["MA_ANALIZ_V72_MANIFEST_SHA"] = args.pin

    from app.archive.versioned_archive import Archive
    from app.api.v751_history_coverage import is_approved_base_pin
    client = r2_client()
    archive = Archive(lambda key: read_r2(client, key), args.pin)
    if not is_approved_base_pin(archive.pin):
        raise SystemExit("PIN_NOT_APPROVED")
    all_targets, skipped = targets(archive, season=args.season, leagues=args.league, limit=args.max_targets)
    print(f"Targets: {len(all_targets)} (skipped {skipped} by filter/limit); pin {args.pin[:12]}…", flush=True)

    # Chunk by (league, season) part for optional parallelism; order preserved.
    chunks = defaultdict(list)
    for target in all_targets:
        chunks[(target["league"], target["season"])].append(target)
    payloads = [dict(pin=args.pin, part=f"{lg}/{sn}", targets=rows)
                for (lg, sn), rows in sorted(chunks.items())]

    if args.workers > 1 and len(payloads) > 1:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            results = list(pool.map(run_chunk, payloads))
    else:
        results = [run_chunk(payload) for payload in payloads]

    groups = combine(results)
    ordered = {k: groups[k] for k in sorted(groups, key=lambda k: (not k.startswith("overall"), k))}
    details = sorted((rec for res in results for rec in res["records"]),
                     key=lambda r: (r["lg"], r["d"], r["uid"]))
    doc = dict(schema=1, tag=tag, pin=args.pin, ran_at=datetime.now(timezone.utc).isoformat(),
               season_filter=args.season, league_filter=args.league,
               funnel=dict(targets=len(all_targets), skipped_by_filter=skipped,
                           scored=groups["overall"]["scored"], ineligible=groups["overall"]["ineligible"],
                           errors=groups["overall"]["errors"], no_simulation=groups["overall"]["no_simulation"]),
               groups=ordered, details=details)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"V10.9_BACKTEST_{tag}.json"
    md_path = out_dir / f"V10.9_BACKTEST_{tag}.md"
    json_path.write_text(json.dumps(doc, indent=1, sort_keys=True), encoding="utf-8")
    md_path.write_text(render(doc, tag), encoding="utf-8")
    overall = groups["overall"]
    print(f"DONE scored={overall['scored']} hits={overall['primary_hits']} "
          f"miss={overall['primary_miss']} ineligible={overall['ineligible']} errors={overall['errors']}")
    print(f"Report: {md_path}")
    print(f"Data:   {json_path}")


if __name__ == "__main__":
    main()