"""V10.9 offline feedback analysis on a backtest report (READ-ONLY).

Reads reports/V10.9_BACKTEST_<tag>.json (produced by v109_backtest.py) and
prints the improvement-loop questions: sample-depth effect, win rate by
primary market, calibration by confidence bucket, and a coupon-level
reconstruction of the live 3-4 leg strategy (distinct matches, implied odds
3-4, maximal joint probability). Nothing is written; no state is touched.

Usage (from backend/):
  python scripts/v109_analyze.py [reports/V10.9_BACKTEST_<tag>.json]
"""
from __future__ import annotations

from collections import defaultdict
from itertools import combinations
import json
from pathlib import Path
import sys

BACKEND = Path(__file__).resolve().parents[1]
DEFAULT = BACKEND.parent / "reports" / "V10.9_BACKTEST_full-20261223.json"


def market_probs(r):
    """Top-pick probability and outcome for each of the three ranking markets."""
    out = []
    tot = sum(r["p1x2"])
    i1 = max(range(3), key=lambda i: r["p1x2"][i])
    home, draw, away = r["h"] > r["a"], r["h"] == r["a"], r["h"] < r["a"]
    out.append((r["p1x2"][i1] / tot, (home, draw, away)[i1]))
    i25 = 1 if r["p25"] * 2 > 10000 else 0
    out.append((max(r["p25"], 10000 - r["p25"]) / 10000, (r["h"] + r["a"] > 2) == bool(i25)))
    ib = 1 if r["pbtts"] * 2 > 10000 else 0
    out.append((max(r["pbtts"], 10000 - r["pbtts"]) / 10000, ((r["h"] > 0) == (r["a"] > 0)) == bool(ib)))
    return out


def main():
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT
    doc = json.loads(path.read_text(encoding="utf-8"))
    details = doc["details"]
    print("records:", len(details))

    depth = defaultdict(lambda: [0, 0])
    for r in details:
        key = "5-7" if min(r["sample"]) < 8 else "8-10"
        depth[key][0] += 1
        depth[key][1] += r["won"]
    print("\n== sample depth ==")
    for k, (n, w) in sorted(depth.items()):
        print(f"{k}: {w}/{n} = {100*w/n:.1f}%")

    mk = defaultdict(lambda: [0, 0])
    for r in details:
        market = r["pick"].split(":")[0]
        mk[market][0] += 1
        mk[market][1] += r["won"]
    print("\n== primary market ==")
    for k, (n, w) in sorted(mk.items(), key=lambda x: -x[1][0]):
        print(f"{k}: {w}/{n} = {100*w/n:.1f}%")

    buck = defaultdict(lambda: [0, 0])
    for r in details:
        b = r["conf"] // 5 * 5
        buck[b][0] += 1
        buck[b][1] += r["won"]
    print("\n== confidence buckets ==")
    for b in sorted(buck):
        n, w = buck[b]
        print(f"{b}-{b+5}%: {w}/{n} = {100*w/n:.1f}% (n={n})")

    days = defaultdict(list)
    for r in details:
        days[r["d"]].append(r)
    stats = {"3": [0, 0, 0.0], "4": [0, 0, 0.0]}
    no_coupon = 0
    for day, rows in sorted(days.items()):
        cands = []
        for mi, r in enumerate(rows):
            for p, won in market_probs(r):
                if p > 0.30:
                    cands.append((p, won, mi))
        if len(cands) < 3:
            no_coupon += 1
            continue
        cands.sort(key=lambda x: -x[0])
        cands = cands[:60]
        best = None
        for count in (3, 4):  # prefers 3, falls back to 4 (live coupon spec)
            if len(cands) < count:
                continue
            for combo in combinations(cands, count):
                if len({c[2] for c in combo}) != count:
                    continue
                p = 1.0
                for pr, _, _ in combo:
                    p *= pr
                if 3.0 <= 1.0 / p <= 4.0 and (best is None or p > best[0]):
                    best = (p, combo, count)
            if best:
                break
        if best is None:
            no_coupon += 1
            continue
        joint, combo, count = best
        stats[str(count)][0] += 1
        stats[str(count)][1] += all(w for _, w, _ in combo)
        stats[str(count)][2] += joint
    print("\n== coupon reconstruction (3-4 legs, odds 3-4, max joint prob, distinct matches) ==")
    tw = tn = 0
    for k in ("3", "4"):
        n, w, psum = stats[k]
        tw += w
        tn += n
        if n:
            print(f"{k} legs: {w}/{n} coupons won = {100*w/n:.1f}% (mean joint prob {psum/n:.2f})")
    print(f"days without an eligible coupon: {no_coupon}/{len(days)}")
    if tn:
        print(f"ALL: {tw}/{tn} = {100*tw/tn:.1f}%")


if __name__ == "__main__":
    main()