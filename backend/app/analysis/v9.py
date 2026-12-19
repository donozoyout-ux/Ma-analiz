"""Retrospective, deterministic models. No fitting or publication side effects."""
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from functools import lru_cache
from heapq import nsmallest
from itertools import groupby
from math import exp, sqrt
from random import Random

MIN = 5
TRIALS = 10_000


@dataclass(frozen=True, slots=True)
class Game:
    day: str
    league: str
    home: str
    away: str
    score: tuple
    home_id: int
    away_id: int
    event: str
    season: str
    kickoff: str
    tech: dict = field(default_factory=dict)


def pair(a, b, limit=100):
    if all(type(n) is int and 0 <= n <= limit for n in (a, b)):
        return a, b


def outcome(h, a):
    return 0 if h > a else 1 if h == a else 2


def vector(scores):
    return (sum(h for h, _ in scores), sum(a for _, a in scores),
            sum((3, 1, 0)[outcome(h, a)] for h, a in scores))


def examples(rows, league):
    """Use only prior dates. Team keys never cross source or season boundaries."""
    recent = defaultdict(lambda: deque(maxlen=MIN))
    rows.sort(key=lambda r: r[0])
    for day, group in groupby(rows, key=lambda r: r[0]):
        games = list(group)
        for _, home, away, h, a, hi, ai in games:
            if min(len(recent[hi]), len(recent[ai])) >= MIN:
                yield (day, league, home, away, h, a, *vector(recent[hi]), *vector(recent[ai]))
        for _, _, _, h, a, hi, ai in games:
            recent[hi].append((h, a))
            recent[ai].append((a, h))


def side_games(games, pid, venue):
    for g in games:
        if g.home_id == pid and venue != 'away':
            yield g, 0
        elif g.away_id == pid and venue != 'home':
            yield g, 1


def oriented(g, i):
    return g.score if not i else g.score[::-1]


def strength(sample):
    n = len(sample)
    if n < MIN:
        return None
    gf, ga, points = vector([oriented(*s) for s in sample])
    attack, defence, form = min(100, 100*gf/(3*n)), max(0, 100-100*ga/(3*n)), 100*points/(3*n)
    return dict(attack=round(attack), defence=round(defence), form=round(form),
                total=round(.3*attack + .3*defence + .4*form))


def nearest(pool, target, cutoff, samples):
    if any(len(s) < MIN for s in samples):
        return 0, []
    x, y, p, u, v, q = (value for s in samples for value in vector([oriented(*r) for r in s[:5]]))

    def distance(row):
        _, league, _, _, _, _, a, b, c, d, e, f = row
        return ((a-x)**2 + (b-y)**2 + (d-u)**2 + (e-v)**2
                + .5*((p-c)**2 + (q-f)**2) + (0 if league == target else 4))

    # Outcomes are not a distance feature. Break ties by recency.
    count = 0
    def eligible():
        nonlocal count
        for entry in pool:
            if entry[0] < cutoff:
                count += 1
                yield entry

    selected = nsmallest(50, eligible(), key=distance)
    return count, [dict(day=r[0], league=r[1], home=r[2], away=r[3], score=[r[4], r[5]],
                        distance=round(sqrt(distance(r)), 2)) for r in selected]


def rates(samples, scores):
    a, b = samples
    x, y, _ = vector([oriented(*s) for s in a])
    u, v, _ = vector([oriented(*s) for s in b])
    form = ((x/len(a)+v/len(b))/2, (u/len(b)+y/len(a))/2)
    return tuple(round(max(.05, min(6, .8*z + .2*sum(s[i] for s in scores)/len(scores)
                                     if len(scores) >= MIN else z)), 4)
                 for i, z in enumerate(form))


def draw(rng, mean):
    threshold, product, k = exp(-mean), rng.random(), 0
    while product > threshold:
        k += 1
        product *= rng.random()
    return k


@lru_cache(maxsize=192)
def simulate(seed, means):
    rng = Random(seed)
    scores = Counter((draw(rng, means[0]), draw(rng, means[1])) for _ in range(TRIALS))
    wins = [0, 0, 0]
    for score, count in scores.items():
        wins[outcome(*score)] += count
    return dict(trials=TRIALS, goals=means, outcomes=wins,
                home_by_two=sum(n for (h,a),n in scores.items() if h-a>=2),
                away_by_two=sum(n for (h,a),n in scores.items() if a-h>=2),
                over15=sum(n for s, n in scores.items() if sum(s) > 1),
                over35=sum(n for s, n in scores.items() if sum(s) > 3),
                over25=sum(n for s, n in scores.items() if sum(s) > 2),
                btts=sum(n for s, n in scores.items() if min(s) > 0),
                top=[dict(score=s, count=n) for s, n in scores.most_common(5)])


@lru_cache(maxsize=2048)
def poisson_result(x, y):
    def mass(mu):
        p = [exp(-mu)]
        for k in range(1, 25):
            p.append(p[-1]*mu/k)
        return p
    a, b = mass(x), mass(y)
    win = sum(p * sum(b[:i]) for i, p in enumerate(a))
    tie = sum(p*q for p, q in zip(a, b))
    return win, tie, max(0, 1-win-tie)


def benchmark(pool, league, cutoff):
    """Compare two methods on prior fixtures, without reading same-day labels."""
    seen = [1, 1, 1]
    hits, errors, n = [0, 0], [0., 0.], 0
    rows = [r for r in pool if r[1] == league and r[0] < cutoff]
    for _, group in groupby(reversed(rows), key=lambda r: r[0]):
        pending = []
        for r in group:
            result = outcome(*r[4:6])
            means = max(.05, min(6, (r[6]+r[10])/10)), max(.05, min(6, (r[7]+r[9])/10))
            models = (poisson_result(*means), [k/sum(seen) for k in seen])
            for i, probs in enumerate(models):
                hits[i] += int(max(range(3), key=probs.__getitem__) == result)
                errors[i] += sum((v - int(j == result))**2 for j, v in enumerate(probs))
            n += 1
            pending.append(result)
        for result in pending:
            seen[result] += 1
    return dict(n=n, hits=hits, brier=[round(e/n, 4) for e in errors] if n >= MIN else None)


LINES = {'goals': (1,2,3), 'half_goals': (0,1), 'second_goals': (0,1),
         'corners': (8,9,10), 'half_corners': (3,4), 'second_corners': (4,),
         'cards': (3,4,5), 'yellow': (3,4), 'half_yellow': (0,1), 'half_red': (0,), 'red': (0,)}


def measurements(sample, extras):
    """Each metric has its own denominator. Missing is never a recorded zero."""
    values = defaultdict(list)
    for g, side in sample:
        data = {**extras.get(g.event, {}), **g.tech, 'goals': g.score}
        for key, total, half in (('second_goals', 'goals', 'half_goals'),
                                 ('second_corners', 'corners', 'half_corners'),
                                 ('second_yellow', 'yellow', 'half_yellow')):
            if total in data and half in data:
                diff = pair(*(f-h for f, h in zip(data[total], data[half])))
                if diff is None:
                    del data[half]
                else:
                    data[key] = diff
        for key, counts in data.items():
            if counts is not None:
                values[key].append((counts[side], counts[1-side]))
        if 'yellow' in data and 'red' in data:
            values['cards'].append(tuple(a+b for a, b in zip(data['yellow'], data['red'])))
    result = {}
    for key, series in values.items():
        n = len(series)
        result[key] = dict(n=n)
        if n >= MIN:
            result[key].update(own=round(sum(a for a,b in series)/n, 2),
                               against=round(sum(b for a,b in series)/n, 2),
                               total=round(sum(a+b for a,b in series)/n, 2))
            for threshold in LINES.get(key, ()):
                result[key]['over'+str(threshold)] = round(sum(a+b>threshold for a,b in series)/n, 4)
            result[key]['both'] = round(sum(min(a,b)>0 for a,b in series)/n, 4)
    return result


def assess(mid, league, cutoff, samples, pool):
    powers = [strength(s) for s in samples]
    count, similar = nearest(pool, league, cutoff, samples)
    scores = [s['score'] for s in similar]
    result = dict(power=powers, sample=[len(s) for s in samples], eligible=count,
                  similar=similar, simulation=None, nearest_outcomes=None,
                  benchmark=benchmark(pool, league, cutoff))
    if all(powers):
        result['simulation'] = simulate(mid, rates(samples, scores))
        if len(scores) >= MIN:
            counts = Counter(outcome(*s) for s in scores)
            result['nearest_outcomes'] = [round(counts[i]/len(scores), 4) for i in range(3)]
    return result
