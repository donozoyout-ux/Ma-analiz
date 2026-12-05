"""Deterministic Poisson previews and evaluation of independently proven publications."""
from collections import Counter
from datetime import datetime
from math import exp, isclose, isfinite, log

from app.analysis.r2_match_analysis import ISTANBUL, cutoff_at, team_key

VERSION = "venue-poisson-v3.1"
PARAMETERS = {"minimum_league_matches": 30, "venue_window": 10, "minimum_venue_matches": 5,
              "prior_matches": 5, "min_expected_goals": .05, "max_expected_goals": 6}
MARKETS = {"1X2": ("1", "X", "2"), "OVER_UNDER_2_5": ("OVER", "UNDER"), "BTTS": ("YES", "NO")}


def poisson(mean):
    values = [exp(-mean)]
    for goals in range(1, 42):
        values.append(values[-1] * mean / goals)
    total = sum(values)
    return [value / total for value in values]


def market_probabilities(home_mean, away_mean):
    home, away = poisson(home_mean), poisson(away_mean)
    outcome = {"1": 0., "X": 0., "2": 0.}
    for h, hp in enumerate(home):
        for a, ap in enumerate(away):
            outcome["1" if h > a else "2" if h < a else "X"] += hp * ap
    under = sum(home[h] * away[a] for h in range(3) for a in range(3 - h))
    both = (1 - home[0]) * (1 - away[0])
    return {"1X2": outcome, "OVER_UNDER_2_5": {"OVER": 1 - under, "UNDER": under},
            "BTTS": {"YES": both, "NO": 1 - both}}


def percent_markets(markets):
    result = {}
    for market, outcomes in markets.items():
        keys = list(outcomes)
        units = {key: int(outcomes[key] * 10000) for key in keys}
        for key in sorted(keys, key=lambda key: outcomes[key] * 10000 - units[key], reverse=True)[:10000 - sum(units.values())]:
            units[key] += 1
        result[market] = {key: value / 100 for key, value in units.items()}
    return result


def known_before(rows, target, cutoff, *, require_evidence):
    games = []
    for row in rows:
        if row["id"] == target["id"] or row["date"] >= min(target["date"], cutoff.date().isoformat()):
            continue
        observed = row["observed_at"]
        if row["regulation"] is not None and (
            (observed is not None and observed < cutoff) or (observed is None and not require_evidence)
        ):
            games.append(row)
    return sorted(games, key=lambda row: (row["date"], row["id"]), reverse=True)


def fit(rows, target):
    home = [row for row in rows if team_key(row["home_team"]) == team_key(target["home_team"])][:PARAMETERS["venue_window"]]
    away = [row for row in rows if team_key(row["away_team"]) == team_key(target["away_team"])][:PARAMETERS["venue_window"]]
    coverage = {"league": len(rows), "home": len(home), "away": len(away)}
    if len(rows) < PARAMETERS["minimum_league_matches"] or min(len(home), len(away)) < PARAMETERS["minimum_venue_matches"]:
        return coverage, None
    base = [max(.05, sum(row["regulation"][i] for row in rows) / len(rows)) for i in (0, 1)]
    prior = PARAMETERS["prior_matches"]
    expected = []
    for index, average in enumerate(base):
        venue_rates = [(sum(row["regulation"][index] for row in games) + prior * average) / (len(games) + prior)
                       for games in (home, away)]
        combined = venue_rates[0] * venue_rates[1] / average
        expected.append(max(PARAMETERS["min_expected_goals"], min(PARAMETERS["max_expected_goals"], combined)))
    return coverage, expected


def settled_outcomes(score):
    home, away = score
    return {"1X2": "1" if home > away else "2" if home < away else "X",
            "OVER_UNDER_2_5": "OVER" if home + away >= 3 else "UNDER",
            "BTTS": "YES" if home and away else "NO"}


def valid_market(market, values):
    return (market in MARKETS and isinstance(values, dict) and values.keys() == set(MARKETS[market])
            and all(type(p) in (float, int) and isfinite(p) and 0 <= p <= 1 for p in values.values())
            and isclose(sum(values.values()), 1, abs_tol=1e-9))


def valid_markets(markets):
    return isinstance(markets, dict) and markets.keys() == MARKETS.keys() and all(
        valid_market(market, values) for market, values in markets.items()
    )


def ordered_time(*values):
    return all(isinstance(ts, datetime) and ts.utcoffset() is not None for ts in values)


def evaluate(rows, *, targets, publications):
    """Publications come from a trusted read-only ledger, never a request body."""
    counts = Counter(receipt["match_id"] for receipt in publications)
    outcomes = {row["id"]: row for row in rows}
    holdout = set(targets)
    metrics = {market: [] for market in MARKETS}
    excluded = Counter()
    receipts = {receipt["match_id"]: receipt for receipt in publications}
    for match_id in sorted(holdout, key=lambda key: (outcomes[key]["date"], key)):
        target = outcomes[match_id]
        receipt = receipts.get(match_id)
        if receipt is None:
            excluded["MISSING_PREMATCH_PUBLICATION"] += 1
            continue
        if counts[match_id] != 1:
            excluded["DUPLICATE_PUBLICATION"] += 1
            continue
        kickoff, published, cutoff = (receipt.get(key) for key in ("kickoff", "published_at", "cutoff"))
        if (not ordered_time(kickoff, published, cutoff) or not cutoff <= published < kickoff
                or kickoff.astimezone(ISTANBUL).date().isoformat() != target["date"]
                or receipt.get("version") != VERSION):
            excluded["INSUFFICIENT_TEMPORAL_EVIDENCE"] += 1
            continue
        history = known_before([row for row in rows if row["id"] not in holdout],
                               target, cutoff.astimezone(ISTANBUL), require_evidence=True)
        if receipt.get("training_ids") != [row["id"] for row in history]:
            excluded["UNVERIFIED_TRAINING_SCOPE"] += 1
            continue
        _, expected = fit(history, target)
        probabilities = receipt.get("probabilities")
        if expected is None or not valid_markets(probabilities):
            excluded["INSUFFICIENT_DATA"] += 1
            continue
        reproduced = market_probabilities(*expected)
        if any(not isclose(p, reproduced[market][key], abs_tol=1e-9)
               for market, values in probabilities.items() for key, p in values.items()):
            excluded["PUBLICATION_CANNOT_BE_REPRODUCED"] += 1
            continue
        for market, actual in settled_outcomes(target["regulation"]).items():
            metrics[market].append((probabilities[market], actual))
    count = len(metrics["1X2"])
    return {"status": "AVAILABLE" if count else "NOT_EVALUABLE",
            "evaluated": count, "excluded": dict(excluded),
            "metrics": {market: summarize(samples) for market, samples in metrics.items()} if count else None}


# A frozen method and a chronological holdout. The raw Poisson output is eligible
# only when it passes predeclared reliability and baseline checks for the market.
MIN_HOLDOUT = 80
MIN_OUTCOMES = 12
MAX_CALIBRATION_ERROR = .08


def calibrate(history):
    dates = sorted({row["date"] for row in history})
    if len(dates) < 2:
        return {"holdout_start": None, "evaluated": 0, "markets": {}}
    split = dates[len(dates) * 3 // 5]
    training = [row for row in history if row["date"] < split]
    samples = {market: [] for market in MARKETS}
    baselines = {market: [] for market in MARKETS}
    for row in history:
        if row["date"] < split:
            continue
        cutoff = cutoff_at(datetime.fromisoformat(row["date"]).date())
        available = known_before(training, row, cutoff, require_evidence=True)
        _, means = fit(available, row)
        if means is None:
            continue
        outcomes = [settled_outcomes(game["regulation"]) for game in available]
        actual = settled_outcomes(row["regulation"])
        for market, probabilities in market_probabilities(*means).items():
            keys = MARKETS[market]
            frequencies = Counter(item[market] for item in outcomes)
            baseline = {key: (frequencies[key] + 1) / (len(outcomes) + len(keys)) for key in keys}
            samples[market].append((probabilities, actual[market]))
            baselines[market].append((baseline, actual[market]))
    reports = {}
    for market, sample in samples.items():
        if not sample:
            continue
        metrics = summarize(sample)
        baseline = summarize(baselines[market])
        reliability = sum(bin["n"] * abs(bin["mean_probability"] - bin["observed_rate"])
                          for bin in metrics["calibration"]) / (len(sample) * len(MARKETS[market]))
        outcome_counts = Counter(actual for _, actual in sample)
        passed = (len(sample) >= MIN_HOLDOUT and all(outcome_counts[key] >= MIN_OUTCOMES for key in MARKETS[market])
                  and reliability <= MAX_CALIBRATION_ERROR and metrics["brier"] <= baseline["brier"]
                  and metrics["log_loss"] <= baseline["log_loss"])
        reports[market] = {"passed": passed, "n": len(sample), "calibration_error": reliability,
                           "brier": metrics["brier"], "baseline_brier": baseline["brier"],
                           "log_loss": metrics["log_loss"], "baseline_log_loss": baseline["log_loss"]}
    return {"holdout_start": split, "evaluated": len(samples["1X2"]), "markets": reports}


def statistical_only(history, match, cutoff, *, calibration=None):
    used = known_before(history, match, cutoff, require_evidence=True)
    coverage, means = fit(used, match)
    if means is None:
        return {"mode": "STATISTICAL_ONLY", "status": "INSUFFICIENT_DATA", "coverage": coverage,
                "probabilities": {}, "calibration": None}
    calibration = calibrate(used) if calibration is None else calibration
    probabilities = {market: values for market, values in market_probabilities(*means).items()
                     if calibration["markets"].get(market, {}).get("passed") is True}
    return {"mode": "STATISTICAL_ONLY", "status": "CALIBRATED" if probabilities else "MODEL_NOT_CALIBRATED",
            "coverage": coverage, "probabilities": probabilities, "calibration": calibration}


def summarize(samples):
    bins = {}
    brier = loss = correct = 0.
    for probabilities, actual in samples:
        prediction = max(probabilities, key=probabilities.__getitem__)
        correct += prediction == actual
        brier += sum((p - (key == actual)) ** 2 for key, p in probabilities.items())
        loss -= log(max(probabilities[actual], 1e-15))
        for key, probability in probabilities.items():
            bucket = min(9, int(10 * probability))
            n, predicted, observed = bins.get((key, bucket), (0, 0., 0))
            bins[key, bucket] = (n + 1, predicted + probability, observed + (key == actual))
    count = len(samples)
    return {"brier": brier / count, "log_loss": loss / count, "accuracy": correct / count,
            "calibration": [{"selection": key, "range": [bucket / 10, (bucket + 1) / 10],
                             "n": n, "mean_probability": predicted / n, "observed_rate": observed / n}
                            for (key, bucket), (n, predicted, observed) in sorted(bins.items())]}


def elo_1x2(history, target):
    """Fixed K=20, home advantage 60, and a smoothed training draw rate."""
    ratings = {}

    def home_strength(match):
        home = team_key(match["home_team"])
        away = team_key(match["away_team"])
        delta = ratings.get(home, 1500) + 60 - ratings.get(away, 1500)
        return home, away, 1 / (1 + 10 ** (-delta / 400))

    draws = 0
    for game in reversed(history):
        home, away, strength = home_strength(game)
        outcome = settled_outcomes(game["regulation"])["1X2"]
        draws += outcome == "X"
        actual = {"1": 1, "X": .5, "2": 0}[outcome]
        change = 20 * (actual - strength)
        ratings[home] = ratings.get(home, 1500) + change
        ratings[away] = ratings.get(away, 1500) - change
    _, _, strength = home_strength(target)
    draw = (draws + 1) / (len(history) + 3)
    return {"1": (1 - draw) * strength, "X": draw, "2": (1 - draw) * (1 - strength)}


def historical_backtest(training, holdout, *, as_of, require_prematch_observations=True):
    """Compare frozen methods on one common holdout from integrity-checked R2 readers.

    The retrospective lane preserves real observation times and relaxes only
    their availability before the target. Neither lane supplies publication receipts.
    """
    if not ordered_time(as_of):
        raise ValueError("BACKTEST_AS_OF_MUST_HAVE_TIMEZONE")
    rows = [*training, *holdout]
    if (len({row["id"] for row in rows}) != len(rows)
            or len({row["league"] for row in rows}) > 1
            or (training and holdout and max(row["date"] for row in training) >= min(row["date"] for row in holdout))):
        raise ValueError("BACKTEST_SCOPE_NOT_CHRONOLOGICAL")

    def observed_score(row):
        score = row["regulation"]
        stamp = row["observed_at"]
        return (isinstance(score, (list, tuple)) and len(score) == 2
                and all(type(goals) is int and goals >= 0 for goals in score)
                and ordered_time(stamp) and stamp <= as_of
                and row["date"] < as_of.astimezone(ISTANBUL).date().isoformat())

    training = sorted((row for row in training if observed_score(row)),
                      key=lambda row: (row["date"], row["id"]), reverse=True)
    samples = {"league_poisson": {k: [] for k in MARKETS}, "elo": {"1X2": []},
               VERSION: {k: [] for k in MARKETS}}
    excluded = Counter()
    retrospective_only = 0
    for target in holdout:
        if not observed_score(target):
            excluded["OUTCOME_OR_OBSERVATION_UNAVAILABLE"] += 1
            continue
        cutoff = cutoff_at(datetime.fromisoformat(target["date"]).date())
        strict_history = known_before(training, target, cutoff, require_evidence=True)
        history = strict_history if require_prematch_observations else training
        _, means = fit(history, target)
        if means is None:
            excluded["INSUFFICIENT_CHRONOLOGICAL_TRAINING"] += 1
            continue
        retrospective_only += not require_prematch_observations and len(history) != len(strict_history)
        league_means = [max(.05, sum(row["regulation"][i] for row in history) / len(history)) for i in (0, 1)]
        predictions = {"league_poisson": market_probabilities(*league_means),
                       "elo": {"1X2": elo_1x2(history, target)}, VERSION: market_probabilities(*means)}
        actual = settled_outcomes(target["regulation"])
        for name, markets in predictions.items():
            for market, probabilities in markets.items():
                samples[name][market].append((probabilities, actual[market]))
    metrics = {}
    for name, markets in samples.items():
        metrics[name] = {}
        for market, sample in markets.items():
            if sample:
                summary = summarize(sample)
                error = sum(bin["n"] * abs(bin["mean_probability"] - bin["observed_rate"])
                            for bin in summary["calibration"]) / (len(sample) * len(MARKETS[market]))
                metrics[name][market] = {"n": len(sample), "brier": summary["brier"],
                                         "log_loss": summary["log_loss"], "calibration_error": error}
    return {"mode": "POINT_IN_TIME_BACKTEST" if require_prematch_observations else "RETROSPECTIVE_SIMULATION",
            "training": len(training), "holdout": len(holdout), "evaluated": len(samples[VERSION]["1X2"]),
            "retrospective_only": retrospective_only, "excluded": dict(excluded), "models": metrics}
