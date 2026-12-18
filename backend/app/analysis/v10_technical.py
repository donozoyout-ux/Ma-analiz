"""Offline technical replay. No I/O. Team and league priors move after the day ends."""
from collections import Counter, defaultdict, deque
from itertools import groupby

from app.analysis.v9 import LINES, MIN, pair

FIELDS = tuple(k for k in LINES if k != "goals")


def valid(values):
    return (isinstance(values, (list, tuple)) and len(values) == 2
            and pair(*values) is not None)


def totals(game):
    data = {k: v for k, v in game.tech.items()
            if k in ("half_goals", "corners", "half_corners", "yellow", "half_yellow", "red")
            and valid(v)}
    data["goals"] = game.score
    for field in ("goals", "corners", "yellow"):
        half = "half_" + field
        if half in data and field in data:
            diff = tuple(f-h for f, h in zip(data[field], data[half]))
            if min(diff) < 0:
                del data[half]
            else:
                data["second_" + field] = diff
    if "yellow" in data and "red" in data:
        data["cards"] = tuple(a+b for a, b in zip(data["yellow"], data["red"]))
    return {k: sum(v) for k, v in data.items() if k in FIELDS}


def technical_replay(games, cutoff):
    history = defaultdict(lambda: deque(maxlen=MIN))
    prior, metrics, coverage = defaultdict(Counter), defaultdict(Counter), defaultdict(Counter)
    seen = set()
    for _, batch in groupby(sorted((g for g in games if g.day < cutoff), key=lambda g: g.day),
                            key=lambda g: g.day):
        updates = []
        for game in batch:
            scope = game.league, game.season
            identity = scope, game.day, frozenset((game.home_id, game.away_id))
            if identity in seen or game.home_id == game.away_id or not valid(game.score):
                raise ValueError("INVALID_TECH_FIXTURE")
            seen.add(identity)
            counts = coverage[scope]
            counts["rows"] += 1
            for field, total in totals(game).items():
                counts[field] += 1
                for line in LINES[field]:
                    key = (*scope, field, line)
                    home = history[key, game.home_id]
                    away = history[key, game.away_id]
                    base = prior[key]
                    label = int(total > line)
                    if min(len(home), len(away)) >= MIN:
                        # Smooth recent match rates with two league observations.
                        reference = (base["hits"] + 1) / (base["n"] + 2)
                        p = (sum(home) + sum(away) + 2 * reference) / (2 * MIN + 2)
                        m = metrics[game.league, field, line]
                        m["n"] += 1
                        m["hits"] += int((p > .5) == label)
                        m["error"] += 2 * (p-label)**2
                        m["base"] += 2 * (reference-label)**2
                    updates.append((home, away, base, label))
        for home, away, base, label in updates:
            home.append(label)
            away.append(label)
            base["n"] += 1
            base["hits"] += label
    return dict(
        coverage=[dict(league=l, season=s, scored=c["rows"],
                       missing={k: c["rows"]-c[k] for k in FIELDS})
                  for (l, s), c in sorted(coverage.items())],
        tests=[dict(league=l, market=f"{field}_over_{line}.5", n=m["n"], hits=m["hits"],
                    accuracy_pct=round(100*m["hits"]/m["n"], 2),
                    brier=round(m["error"]/m["n"], 5), league_brier=round(m["base"]/m["n"], 5))
               for (l, field, line), m in sorted(metrics.items())])
