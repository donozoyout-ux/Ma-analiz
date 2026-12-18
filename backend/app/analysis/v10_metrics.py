"""Per-market retrospective metrics. Never mix different target spaces."""
from collections import deque

WINDOW = 450


def skill(error, reference):
    return round(100 * (1 - error / reference), 3) if reference > 0 else None


class Metrics:
    def __init__(self):
        self.n = self.hits = 0
        self.error = self.reference = 0.0
        self.window = deque(maxlen=WINDOW)
        self.latest = None

    def add(self, day, probabilities, baseline, actual):
        pick = max(range(len(probabilities)), key=probabilities.__getitem__)
        probability = probabilities[pick]
        error, reference = (sum((p - (i == actual)) ** 2 for i, p in enumerate(dist))
                            for dist in (probabilities, baseline))
        self.n += 1
        self.hits += int(pick == actual)
        self.error += error
        self.reference += reference
        self.window.append((error, reference))
        # 1X2 indices are home/draw/away. Binary indices are no/yes.
        self.latest = dict(day=day, pick=pick, actual=actual, hit=pick == actual,
                           probability_pct=round(100 * probability, 3),
                           fair_odds=round(1 / probability, 3))

    def report(self):
        recent = None
        if len(self.window) == WINDOW:
            recent = skill(*(sum(values) for values in zip(*self.window)))
        return dict(n=self.n, hits=self.hits, misses=self.n-self.hits,
                    accuracy_pct=round(100*self.hits/self.n, 2),
                    brier=round(self.error/self.n, 5), league_brier=round(self.reference/self.n, 5),
                    skill_pct=skill(self.error, self.reference), skill_last_450_pct=recent,
                    latest=self.latest)
