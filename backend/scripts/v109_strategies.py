"""V10.9 strategy experiment: coupon-selection improvements from backtest feedback.

READ-ONLY offline experiment on a v109_backtest report. Evaluates, on a strict
time split (fit 2024-25 + 2025-26, validate 2026-27), coupon-selection variants
on top of the live strategy (ops/group-coupon.mjs -> pinned combine(), ported
below faithfully: per-fixture groups, 1-5 legs, implied odds window [3,4],
maximal joint probability, log-odds bins):

  S0  baseline            - engine probabilities, implied odds (archive has no odds)
  S1  league filter (C)   - drop legs from train-split weak leagues
  S2  calibrated (A+B)    - DP objective = empirically calibrated probabilities
  S3  calibrated+filter   - S2 + S1
  S4  calibrated gate (B) - drop legs with calibrated probability < threshold

Calibration: per leg key (market,index), raw probability bucketed at 0.05 width,
empirical win rate shrunk toward the key's train base rate (k=20, empirical Bayes).
This is the feedback loop: v109_backtest -> details -> this script -> table for ops.

Usage (from backend/):
  python scripts/v109_strategies.py [details.json]            # experiment report
  python scripts/v109_strategies.py --emit-calibration [...]  # JS table for ops/group-coupon.mjs
"""
from __future__ import annotations

from collections import defaultdict
from itertools import product
import json
import math
from pathlib import Path
import sys

BACKEND = Path(__file__).resolve().parents[1]
DEFAULT = BACKEND.parent / "reports" / "V10.9_BACKTEST_full-20261223.json"

TRAIN_SEASONS = {"2024-2025", "2025-2026"}
TEST_SEASONS = {"2026-2027"}
SHRINK_K = 20
BUCKET = 0.05
LEAGUE_MISPRICE = 0.03   # block a league when its Brier exceeds overall by >3% (train only)
LEAGUE_MIN_N = 100
GATE_THRESHOLDS = (0.30, 0.35, 0.40)
MARKETS = ("1X2", "OVER_1_5", "OVER_2_5", "OVER_3_5", "BTTS")


def legs_of(r):
    """Every priced leg of one match: (market, index, engine_prob, won)."""
    out = []
    tot = sum(r["p1x2"]) or 1
    home, draw, away = r["h"] > r["a"], r["h"] == r["a"], r["h"] < r["a"]
    actual_1x2 = 0 if home else 1 if draw else 2
    for i in range(3):
        out.append(("1X2", i, r["p1x2"][i] / tot, actual_1x2 == i))
    for market, count, actual in (("OVER_1_5", r["p15"], int(r["h"] + r["a"] > 1)),
                                  ("OVER_2_5", r["p25"], int(r["h"] + r["a"] > 2)),
                                  ("OVER_3_5", r["p35"], int(r["h"] + r["a"] > 3)),
                                  ("BTTS", r["pbtts"], int(r["h"] > 0 and r["a"] > 0))):
        p_over = count / 10000
        out.append((market, 0, 1 - p_over, actual == 0))
        out.append((market, 1, p_over, actual == 1))
    return out


def bucket(p):
    return min(int(p / BUCKET), int(1 / BUCKET) - 1)


def fit_calibration(rows):
    """{(market,index): {bucket: [wins, n]}} plus base rates."""
    hist = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    base = defaultdict(lambda: [0, 0])
    for r in rows:
        for market, index, p, won in legs_of(r):
            cell = hist[(market, index)][bucket(p)]
            cell[0] += won
            cell[1] += 1
            base[(market, index)][0] += won
            base[(market, index)][1] += 1
    table = {}
    for key, buckets in hist.items():
        bw, bn = base[key]
        prior = bw / bn if bn else 0.5
        table[key] = {b: (w + SHRINK_K * prior) / (n + SHRINK_K) for b, (w, n) in buckets.items()}
        table[key]["_prior"] = prior
    return table


def calibrate(table, market, index, p):
    entry = table.get((market, index))
    if not entry:
        return p
    return entry.get(bucket(p), entry["_prior"])


def league_reliability(rows):
    """Per-league Brier score across every candidate leg (lower = better calibrated).
    Mean-probability comparisons are structurally degenerate (each match's 11 legs
    sum to exactly 5.0), so Brier is the honest per-league calibration signal."""
    stats = defaultdict(lambda: [0.0, 0])
    for r in rows:
        for market, index, p, won in legs_of(r):
            stats[r["lg"]][0] += (p - float(won)) ** 2
            stats[r["lg"]][1] += 1
    return {lg: (sse / n if n else None, n) for lg, (sse, n) in stats.items()}


def combine(groups, prob_key, target=3.5, count=None, min_legs=1):
    """Faithful port of the pinned frontend combine(groups,count,target,strictDaily=true).
    count=None mirrors the 1-5 leg search (min_legs filters the surfaced options);
    count=N mirrors combine(groups,N,...): exactly N legs, DP still builds the
    1..N-1 building blocks, only paths[N] is surfaced."""
    paths = [dict() for _ in range(6)]
    paths[0][0] = dict(odds=1.0, prob=1.0, picks=())
    for group in groups:
        for n in range(count or 5, 0, -1):
            for prev in list(paths[n - 1].values()):
                for leg in group:
                    if any(p["fid"] == leg["fid"] for p in prev["picks"]):
                        continue
                    odds = prev["odds"] * leg["odds"]
                    if odds > 4:
                        continue
                    prob = prev["prob"] * leg[prob_key]
                    b = 10000 if odds >= 3 else int(math.log(odds) * 100)
                    old = paths[n].get(b)
                    if old is None or prob > old["prob"]:
                        paths[n][b] = dict(odds=odds, prob=prob, picks=prev["picks"] + (leg,))
    if count:
        options = list(paths[count].values())
    else:
        options = [x for n in range(min_legs, 6) for x in paths[n].values()]
    eligible = [o for o in options if 3 <= o["odds"] <= 4]
    eligible.sort(key=lambda o: (-o["prob"], abs(math.log(o["odds"] / target))))
    return eligible[0] if eligible else None


def evaluate(rows, prob_key, blocked, gate, min_legs=1, spec="min_legs"):
    """Rebuild day coupons from the scored rows; win = every leg won.
    spec="min_legs": DP over 1-5 legs, options filtered to >=min_legs.
    spec="live34":   the shipped ops spec — exactly 3 legs, fall back to exactly 4."""
    by_day = defaultdict(list)
    for r in rows:
        by_day[r["d"]].append(r)
    coupons = won = 0
    legs_sum = eng_sum = cal_sum = 0.0
    for day in sorted(by_day):
        per_match = defaultdict(list)
        for r in by_day[day]:
            for market, index, p, w in legs_of(r):
                cp = calibrate(CAL, market, index, p)
                if gate is not None and cp < gate:
                    continue
                if r["lg"] in blocked:
                    continue
                per_match[r["uid"]].append(dict(fid=r["uid"], odds=1 / p, prob=p, cal=cp, won=w))
        groups = list(per_match.values())
        if spec == "live34":
            best = combine(groups, prob_key, count=3) or combine(groups, prob_key, count=4)
        else:
            best = combine(groups, prob_key, min_legs=min_legs)
        if best is None:
            continue
        coupons += 1
        won += all(leg["won"] for leg in best["picks"])
        legs_sum += len(best["picks"])
        eng = 1.0
        cal = 1.0
        for leg in best["picks"]:
            eng *= leg["prob"]
            cal *= leg["cal"]
        eng_sum += eng
        cal_sum += cal
    return dict(coupons=coupons, won=won,
                rate=round(100 * won / coupons, 1) if coupons else None,
                mean_legs=round(legs_sum / coupons, 2) if coupons else None,
                mean_engine_joint=round(eng_sum / coupons, 3) if coupons else None,
                mean_calibrated_joint=round(cal_sum / coupons, 3) if coupons else None)


def emit_calibration(rows, pin):
    """JS const table for ops/group-coupon.mjs, fitted on every available record."""
    table = fit_calibration(rows)
    out = {}
    for (market, index), entry in sorted(table.items()):
        buckets = {str(b): round(p, 4) for b, p in entry.items() if b != "_prior"}
        out[f"{market}:{index}"] = {"prior": round(entry["_prior"], 4), "b": buckets}
    body = json.dumps(out, separators=(",", ":"), sort_keys=True)
    header = (
        "// V10.9 feedback loop: calibrated leg probabilities fitted offline from the verified\n"
        f"// archive backtest (pin {pin}) via backend/scripts/v109_strategies.py --emit-calibration\n"
        "// ({n} matches). The engine's raw 1X2 probabilities understate home sides and overstate\n"
        "// away sides (validated out-of-sample on 2026-27); goal markets calibrate within ~1.3pp.\n"
        "// bucket = floor(p/0.05) clamped to 0..19; missing bucket -> prior; shrinkage k=20.\n"
        "// Regenerate after every backtest run; keep this table and the experiment report in sync.\n"
    ).format(n=len(rows))
    print(header + "const CAL=" + body + ";")


def main():
    global CAL
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    emit = "--emit-calibration" in sys.argv
    path = Path(args[0]) if args else DEFAULT
    doc = json.loads(path.read_text(encoding="utf-8"))
    details = doc["details"]
    if emit:
        emit_calibration(details, doc.get("pin", "?"))
        return
    train = [r for r in details if r["sn"] in TRAIN_SEASONS]
    test = [r for r in details if r["sn"] in TEST_SEASONS]
    print(f"records: {len(details)} (train {len(train)}, test {len(test)})")

    CAL = fit_calibration(train)
    reliability = league_reliability(train)
    overall_brier = sum((p - float(w)) ** 2 for r in train
                        for _, _, p, w in legs_of(r)) / max(1, sum(len(legs_of(r)) for r in train))
    print(f"\n== league calibration (train Brier across all legs; overall {overall_brier:.4f}) ==")
    weak = set()
    for lg, (brier, n) in sorted(reliability.items(), key=lambda x: -(x[1][0] or 0)):
        flag = ""
        if n >= LEAGUE_MIN_N and brier is not None and brier > overall_brier * (1 + LEAGUE_MISPRICE):
            weak.add(lg)
            flag = "  <- S1 block (worse than overall by >3%)"
        print(f"{lg}: Brier {brier:.4f} (n={n}){flag}")
    print("blocked:", sorted(weak) or "none")
    test_brier = defaultdict(lambda: [0.0, 0])
    for r in test:
        for _, _, p, w in legs_of(r):
            test_brier[r["lg"]][0] += (p - float(w)) ** 2
            test_brier[r["lg"]][1] += 1
    print("test-split Brier (monitoring; extended leagues have no train history):")
    for lg, (sse, n) in sorted(test_brier.items(), key=lambda x: -(x[1][0] / max(x[1][1], 1))):
        print(f"  {lg}: {sse/n:.4f} (n={n})")

    print("\n== calibration quality (train-fit, applied to test) ==")
    print("leg key            n(test)  mean engine p   empirical rate")
    seen = defaultdict(lambda: [0, 0.0, 0])
    for r in test:
        for market, index, p, won in legs_of(r):
            key = f"{market}:{index}"
            seen[key][0] += 1
            seen[key][1] += p
            seen[key][2] += won
    for key in sorted(seen):
        n, psum, w = seen[key]
        print(f"{key:<18} {n:>7}  {psum/n:>10.3f}  {w/n:>14.3f}")

    variants = [
        ("S0 baseline (1-5 legs)", "prob", set(), None, 1, "min_legs"),
        ("S0-live spec 3->4 (shipped)", "prob", set(), None, 1, "live34"),
        ("S1 league filter (C)", "prob", weak, None, 1, "min_legs"),
        ("S2 calibrated (A+B)", "cal", set(), None, 1, "min_legs"),
        ("S2b calibrated, min 2 legs", "cal", set(), None, 2, "min_legs"),
        ("S2c calibrated, min 3 legs", "cal", set(), None, 3, "min_legs"),
        ("S5-live spec 3->4 calibrated (SHIP)", "cal", set(), None, 1, "live34"),
        ("S3 calibrated+filter (A+B+C)", "cal", weak, None, 1, "min_legs"),
    ]
    for t in GATE_THRESHOLDS:
        variants.append((f"S4 gate>={t:.2f} (B)", "prob", set(), t, 1, "min_legs"))
    for split, rows in (("TRAIN", train), ("TEST", test)):
        print(f"\n== {split} ==")
        print(f"{'variant':<38} {'coupons':>8} {'won':>5} {'rate':>7} {'legs':>6} {'engJ':>6} {'calJ':>6}")
        for name, key, blocked, gate, min_legs, spec in variants:
            res = evaluate(rows, key, blocked, gate, min_legs, spec)
            print(f"{name:<38} {res['coupons']:>8} {res['won']:>5} {str(res['rate'])+'%':>7} "
                  f"{str(res['mean_legs']):>6} {str(res['mean_engine_joint']):>6} {str(res['mean_calibrated_joint']):>6}")


if __name__ == "__main__":
    main()