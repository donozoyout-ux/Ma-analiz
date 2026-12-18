"""Run from backend: python -m app.analysis.v10_audit --as-of 2026-12-18 --open-dir DIR
Add --previous for regular-season 2024-25 and 2025-26 subfolders. Use --pinned for the configured read-only archive. Never publish or train.
"""
import argparse
from collections import defaultdict
from app.analysis.v10_metrics import Metrics
from datetime import date
from itertools import groupby
import json
from math import exp
from pathlib import Path

from app.analysis.v10_technical import technical_replay, valid
from app.analysis.v9 import Game, examples, pair, outcome, poisson_result

OPEN = {"nl.1": ("Netherlands Eredivisie 2026/27", 306),
        "en.2": ("English Championship 2026/27", 552)}
LEAGUES = "en.pl es.1 de.bl1 it.1 fr.1 tr.1 be.1 nl.1 en.2 uefa.cl uefa.el uefa.ecl".split()


def season_input(league, body, cutoff, *, start=2026, technical=None):
    name, count = OPEN[league]
    if start not in (2024, 2025, 2026):
        raise ValueError("YEAR")
    name = name.replace("2026/27", f"{start}/{(start+1)%100:02}")
    rows = body["matches"]
    if league == "en.2" and start < 2026:
        rows = [row for row in rows if "Matchday " in row["round"]]
    if body["name"] != name or len(rows) != count:
        raise ValueError("SEASON_SCOPE")
    seen, games, gaps = set(), [], []
    for row in rows:
        day = row["date"]
        home, away = row["team1"], row["team2"]
        if (date.fromisoformat(day).isoformat() != day or not f"{start}-07-01" <= day < f"{start+1}-07-01"
                or not all(isinstance(x, str) and x.strip() for x in (home, away))
                or home == away or (home, away) in seen):
            raise ValueError("FIXTURE_IDENTITY")
        seen.add((home, away))
        if day >= cutoff:
            continue
        score = row.get("score")
        ft = score.get("ft") if isinstance(score, dict) else None
        if str(row.get("status", "")).upper() not in ("", "FT", "FINISHED", "FINAL") or ft is None:
            gaps.append([day, home, away])
            continue
        if not isinstance(ft, list) or len(ft) != 2 or pair(*ft) is None:
            raise ValueError("SCORE")
        games.append((day, home, away, *ft, home, away))
        if technical is not None:
            ht = score.get("ht")
            tech = {"half_goals": tuple(ht)} if valid(ht) else {}
            technical.append(Game(day, league, home, away, tuple(ft), home, away,
                                  f"{league}/{day}/{home}/{away}", f"{start}-{start+1}", "", tech))
    return dict(scored=len(games), missing_or_unresolved=len(gaps), last_score=max(
        (r[0] for r in games), default=None), review=sorted(gaps)), list(examples(games, league))


def markets(row, rates=None):
    # v9 form features contain only the previous five games per team.
    x = max(.05, min(6, (row[6] + row[10]) / 10))
    y = max(.05, min(6, (row[7] + row[9]) / 10))
    if rates is not None:
        x, y = rates
    h, a = row[4:6]
    yield "1X2", poisson_result(x, y), outcome(h, a)
    both = (1 - exp(-x)) * (1 - exp(-y))
    yield "BTTS", (1-both, both), int(min(h, a) > 0)
    mass = under = exp(-x-y)
    for k in (1, 2, 3):
        mass *= (x+y)/k
        under += mass
        yield f"OVER_{k}.5", (under, 1-under), int(h+a > k)


def replay(pool, cutoff, *, summary=None):
    """Retrospective final scores only. Never use this as live performance."""
    results, prior = defaultdict(Metrics), {}
    rows = sorted((r for r in pool if r[0] < cutoff), key=lambda r: r[:4])
    for _, batch in groupby(rows, key=lambda r: r[0]):
        updates = []
        for row in batch:
            for market, probs, label in markets(row):
                key = row[1], market
                counts = prior.setdefault(key, [1]*len(probs))
                baseline = [v/sum(counts) for v in counts]
                results[key].add(row[0], probs, baseline, label)
                if summary is not None:
                    summary[market].add(row[0], probs, baseline, label)
                updates.append((counts, label))
        for counts, label in updates:
            counts[label] += 1
    return [dict(league=league, market=market, **s.report())
            for (league, market), s in sorted(results.items())]


def pinned(cutoff):
    from os import getenv
    from app.api.local_archive import _candidate
    from app.analysis.v9_index import load_base, load_history, pins
    archive = _candidate()
    if not archive or getenv("MA_ANALIZ_V75_HISTORY_PIN") != pins.PIN:
        raise ValueError("PIN_REQUIRED")
    games, pool = load_base(archive)
    pool, extra = load_history(archive, pool)
    coverage = {}
    for league in LEAGUES:
        rows = [g for g in games if g.league == league and g.season == "2026-2027" and g.day < cutoff]
        coverage[league] = dict(scored=len(rows), last_score=max((g.day for g in rows), default=None),
                                missing={k: sum(k not in g.tech for g in rows)
                                         for k in ("corners", "half_corners", "red", "yellow")})
    return dict(base_loaded=len(games), historical_loaded=extra, season=coverage), pool, games


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", required=True, type=date.fromisoformat)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--open-dir", type=Path)
    mode.add_argument("--pinned", action="store_true")
    parser.add_argument("--previous", action="store_true")
    args = parser.parse_args()
    if args.previous and args.pinned:
        parser.error("--previous requires --open-dir")
    cutoff = args.as_of.isoformat()
    if args.pinned:
        coverage, pool, games = pinned(cutoff)
    else:
        coverage, pool, games = {}, [], []
        for start in ((2024, 2025, 2026) if args.previous else (2026,)):
            year = f"{start}-{(start+1)%100:02}"
            folder = args.open_dir / year if start != 2026 else args.open_dir
            for league in OPEN:
                body = json.loads((folder / (league+".json")).read_text(encoding="utf-8"))
                key = f"{year}/{league}" if args.previous else league
                coverage[key], rows = season_input(league, body, cutoff, start=start, technical=games)
                pool.extend(rows)
    from app.analysis.v10_challenger import compare, RECENT
    summary = defaultdict(Metrics)
    tests = replay(pool, cutoff, summary=summary)
    print(json.dumps(dict(mode="retrospective_only", before=cutoff, coverage=coverage,
                          technical=technical_replay(games, cutoff),
                          recent_from=RECENT, comparison=compare(pool, cutoff),
                          tests=tests, overall={k: v.report() for k, v in summary.items()}), ensure_ascii=False))


if __name__ == "__main__":
    main()
