"""Fixed, offline comparison. No fitting or automatic model selection."""
from collections import defaultdict
from dataclasses import dataclass
from itertools import groupby

from app.analysis.v10_metrics import Metrics

RECENT = "2026-07-01"


@dataclass
class Rates:
    games: int = 0
    scored: int = 0
    conceded: int = 0

    def record(self, scored, conceded):
        self.games += 1
        self.scored += scored
        self.conceded += conceded


class Season:
    """Track eligible previous days only. The opening five games seed each team once."""
    def __init__(self):
        self.teams = {}
        self.venue = Rates()

    def rates(self, row):
        home = self.teams.setdefault(row[2], Rates(5, row[6], row[7]))
        away = self.teams.setdefault(row[3], Rates(5, row[9], row[10]))
        v = self.venue
        # Fixed 40-game prior for venue advantage, 10 games for team strength.
        h = (v.scored + 60) / (v.games + 40)
        a = (v.conceded + 48) / (v.games + 40)
        mean = (h+a)/2

        def expected(venue, attack, defense):
            strength = (attack.scored + 10*mean) / (attack.games + 10)
            weakness = (defense.conceded + 10*mean) / (defense.games + 10)
            return min(6., max(.05, venue * (strength/mean) * (weakness/mean)))

        return expected(h, home, away), expected(a, away, home)

    def record(self, row):
        h, a = row[4:6]
        self.teams[row[2]].record(h, a)
        self.teams[row[3]].record(a, h)
        self.venue.record(h, a)


def compare(pool, cutoff):
    from app.analysis.v10_audit import markets
    priors = {}
    totals = defaultdict(Metrics)
    seasons = defaultdict(Season)
    rows = sorted((r for r in pool if r[0] < cutoff), key=lambda r: r[:4])
    for day, batch in groupby(rows, key=lambda r: r[0]):
        year = int(day[:4]) - int(day[5:7] < "07")
        updates = []
        for row in batch:
            league = row[1]
            season = seasons[league, year]
            rates = season.rates(row)
            labels = []
            for old, new in zip(markets(row), markets(row, rates), strict=True):
                market, original, actual = old
                counts = priors.setdefault((league, market), [1]*len(original))
                base = tuple(x/sum(counts) for x in counts)
                # Binary markets get a conservative blend with empirical league rates.
                weight = .85 if market == "1X2" else .5
                candidate = tuple(weight*p + (1-weight)*q for p, q in zip(new[1], base, strict=True))
                for scope in ("all", "recent") if day >= RECENT else ("all",):
                    totals[scope, market, "original"].add(day, original, base, actual)
                    totals[scope, market, "candidate"].add(day, candidate, base, actual)
                labels.append((counts, actual))
            updates.append((season, row, labels))
        for season, row, labels in updates:
            season.record(row)
            for counts, label in labels:
                counts[label] += 1
    return [dict(period=scope, market=market, model=model, **stats.report())
            for (scope, market, model), stats in sorted(totals.items())]
