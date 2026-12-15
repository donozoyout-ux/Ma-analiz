"""Experimental evaluation. Never use a single score feed to certify a prediction."""
from collections import defaultdict, deque
from datetime import timedelta
from math import log

from app.analysis import local_model_selection as selection
from app.analysis.local_rating import Replay
from app.storage.r2_daily import IST, instant
from app.storage.r2_prediction_ledger import MARKETS, TECH, validate_probabilities


def observed(row):
    actual = {}
    if not row or row["status"] != "FINISHED":
        return actual
    if row.get("score") is not None:
        h, a = row["score"]
        actual.update({"1X2": 0 if h > a else 1 if h == a else 2,
                       "OVER_2_5": int(h+a > 2), "BTTS": int(min(h, a) > 0)})
    for market, (field, line) in TECH.items():
        pair = row.get(field)
        if pair and len(pair) == 2 and all(type(x) is int and x >= 0 for x in pair):
            actual[market] = int(sum(pair) > line)
    return actual


def card_result(card, outcome):
    key = card["key"]
    h, a = outcome["score"]
    if key == "scores":
        score = f"{h}–{a}"
        return card["labels"].index(score) if score in card["labels"] else len(card["labels"])-1
    goals = {"1x2": 0 if h > a else 1 if h == a else 2,
             "asian": int(h-a < 2), "btts": int(min(h, a) > 0),
             **{f"o{n}5": int(h+a > n) for n in (1, 2, 3)}}
    if key in goals:
        return goals[key]
    field, index, line = {
        "cornersNone": ("corners", None, 9), "corners0": ("corners", 0, 4),
        "corners1": ("corners", 1, 4), "first_half_cornersNone": ("first_half_corners", None, 4),
        "yellow_cardsNone": ("yellow_cards", None, 3), "red_cardsNone": ("red_cards", None, 0)
    }[key]
    pair = outcome.get(field)
    receipts = outcome["source_receipts"]
    if (pair and len(pair) == 2 and all(type(x) is int and x >= 0 for x in pair)
            and len(receipts) == 2 and all(r.get(field) == pair for r in receipts)):
        return int((sum(pair) if index is None else pair[index]) > line)
    return None


def evaluate(state, now, days):
    if days not in (7, 30, 90) or now.utcoffset() is None:
        raise ValueError("REPORT_WINDOW")
    start = now.astimezone(IST).date() - timedelta(days=days-1)
    rows = {r["id"]: r for group in state["days"].values() for r in group}
    groups = defaultdict(list)
    details = {}
    provisional = defaultdict(list)
    extended = defaultdict(list)
    for mid, saved in state["predictions"].items():
        p = saved["payload"]
        stamp = instant(p["created_at"])
        if stamp.astimezone(IST).date() < start or stamp > now:
            continue
        if mid != p["match_id"] or stamp >= instant(p["kickoff"]):
            raise ValueError("NOT_PREMATCH")
        row = rows.get(mid)
        if row and (row["league_id"] != p["league"] or row["home_team"] != p["home_team"]
                    or row["away_team"] != p["away_team"]):
            raise ValueError("RESULT_IDENTITY")
        changed = row and (instant(row["kickoff_time"]) != instant(p["kickoff"])
                           or row["status"] in {"POSTPONED", "REPLACED", "UNCONFIRMED"})
        actual = {}
        if row and not changed and instant(p["kickoff"]) < instant(row["source_observed_at"]) <= now:
            actual = observed(row)
        settlement = state["settlements"].get(mid)
        verified = {}
        if settlement and not changed:
            s = settlement["payload"]
            if s["prediction_sha256"] != saved["sha256"] or s["match_id"] != mid:
                raise ValueError("SETTLEMENT_CONFLICT")
            if instant(p["kickoff"]) < instant(s["observed_at"]) <= now:
                verified = s["actual"]
                if any(actual.get(k) != v for k, v in verified.items()):
                    raise ValueError("RESULT_CONFLICT")
        analysis = state.get("analyses", {}).get(mid)
        if analysis and instant(analysis["created_at"]) <= now:
            outcome = state.get("outcomes", {}).get(mid) if verified and not changed else None
            for card in analysis["cards"]:
                values = card["values"]
                label = card_result(card, outcome) if outcome else None
                if changed or not values:
                    status = "insufficient"
                elif label is None:
                    status = "pending"
                else:
                    pick = max(range(len(values)), key=values.__getitem__)
                    status = "correct" if pick == label else "incorrect"
                extended[card["key"]].append((status, values, label))
        forecast = p["forecast"]
        validate_probabilities(forecast["output"])
        details[mid] = {}
        for market in MARKETS:
            probs = forecast["output"].get(market)
            pick = max(range(len(probs)), key=probs.__getitem__) if probs else None
            if changed or not probs or (row and row["status"] in {"CANCELLED", "REPLACED", "POSTPONED", "FINISHED"}
                             and market not in actual):
                status = "insufficient"
            elif market not in verified:
                status = "pending"
            else:
                status = "correct" if pick == verified[market] else "incorrect"
            details[mid][market] = dict(status=status, actual=actual.get(market), pick=pick,
                                        verified=market in verified,
                                        provisional_correct=(pick == actual[market] if pick is not None
                                                             and market in actual else None))
            for league in ("all", p["league"]):
                if status == "pending" and market in actual:
                    provisional[forecast["model"], league, market].append(pick == actual[market])
                groups[forecast["model"], league, market].append((status, probs, verified.get(market)))
    models = defaultdict(dict)
    for (model, league, market), values in groups.items():
        models[model, league][market] = dict(metrics(values),
            provisional_total=len(provisional[model, league, market]),
            provisional_correct=sum(provisional[model, league, market]))
    return dict(analysis_markets={k: metrics(v) for k, v in extended.items()},
                days=days, predictions=len(details), records=details, publishable=False,
                models=[dict(model=m, league=l, markets=v, publishable=False)
                        for (m, l), v in sorted(models.items())],
                weights_changed=False, source="EXPERIMENTAL", promotion="NO_GO")


def metrics(values):
    counts = dict(correct=0, incorrect=0, pending=0, insufficient=0)
    bins = defaultdict(list)
    brier = loss = 0.
    for status, probs, y in values:
        counts[status] += 1
        if status not in ("correct", "incorrect"):
            continue
        loss -= log(max(1e-15, probs[y]))
        brier += sum((p-int(i == y))**2 for i, p in enumerate(probs)) / (2 if len(probs) == 2 else 1)
        # Top-label reliability for 1X2, positive-class reliability for binary markets.
        confidence, hit = (max(probs), int(status == "correct")) if len(probs) > 2 else (probs[1], y)
        bins[min(9, int(confidence*10))].append((confidence, hit))
    n = counts["correct"] + counts["incorrect"]
    calibration = [dict(bin=k, count=len(v), predicted=sum(p for p, _ in v)/len(v),
                        observed=sum(y for _, y in v)/len(v)) for k, v in sorted(bins.items())]
    return dict(**counts, matches=n, total=len(values), accuracy=counts["correct"]/n if n else None,
                brier=brier/n if n else None, log_loss=loss/n if n else None, calibration=calibration,
                ece=sum(abs(b["predicted"]-b["observed"])*b["count"] for b in calibration)/n if n else None)


def chronological(rows):
    """Fixed Elo/Poisson and technical model, training dates only. No held-out updates.

    A retrospective diagnostic: archive ingest timestamps do not establish historic availability.
    """
    from datetime import date
    import json
    dates = sorted({r["date"] for r in rows})
    if len(dates) < 10:
        raise ValueError("INSUFFICIENT_DATES")
    val, test = dates[len(dates)*6//10], dates[len(dates)*8//10]
    replay = Replay()
    history = defaultdict(lambda: deque(maxlen=20))
    tech = defaultdict(lambda: deque(maxlen=20))
    batches = defaultdict(list)
    for row in rows:
        batches[row["date"]].append(row)
    scores = {"validation": defaultdict(list), "test": defaultdict(list)}
    counts = defaultdict(int)
    for stamp in dates:
        stage = "train" if stamp < val else "validation" if stamp < test else "test"
        day = date.fromisoformat(stamp)
        adapted = []
        for row in sorted(batches[stamp], key=lambda r: str(r["provider_match_id"])):
            counts[stage] += 1
            league = row["league"]
            h, a = [(league, "bzzoiro", str(row[s+"_provider_team_id"])) for s in ("home", "away")]
            x, y = row["regulation"]
            if stage == "train":
                for team, opp, g, c in ((h, a, x, y), (a, h, y, x)):
                    history[team].append((day, g, c, team == h, replay.rating[opp]))
                    for field in selection.MARKETS:
                        if row.get(field) is not None:
                            tech[team, field].append((day, sum(row[field])))
                adapted.append(dict(league=league, home_identity=json.dumps(h[1:]), away_identity=json.dumps(a[1:]),
                                    home_score=x, away_score=y, home_team=row["home_team"], away_team=row["away_team"]))
                continue
            params = selection.lambdas(history, replay.rating, h, a, day)
            actual = observed(dict(row, score=row["regulation"]))
            outputs = {}
            if params:
                dist = selection.distribution(*params["ELO_POISSON"])
                outputs["1X2"] = dist["1X2"]
                for market in ("OVER_2_5", "BTTS"):
                    outputs[market] = [1-dist[market], dist[market]]
                for market, (field, line) in TECH.items():
                    candidates = selection.technical_candidates(tech[h, field], tech[a, field], line, day)
                    if candidates:
                        p = candidates["NEG_BINOM_RECENCY"]
                        outputs[market] = [1-p, p]
            for market in MARKETS:
                probs = outputs.get(market)
                label = actual.get(market)
                status = "insufficient"
                if probs and label is not None:
                    status = "correct" if max(range(len(probs)), key=probs.__getitem__) == label else "incorrect"
                scores[stage][market].append((status, probs, label))
        if adapted:
            replay.apply_day(adapted)
    return dict(counts=dict(counts), validation_start=val, test_start=test, weights_changed=False,
                retrospective=True, publishable=False, scores={stage: {k: metrics(v) for k, v in by_market.items()}
                                                           for stage, by_market in scores.items()})


def training_rows(history, state, now):
    """Offline inputs only. Replay both receipts before admitting a new result."""
    from app.storage.r2 import InMemoryObjectStore
    from app.storage.r2_prediction_ledger import write, settle

    def identity(r):
        return (r["league"], r["date"], str(r["home_provider_team_id"]), str(r["away_provider_team_id"]))

    rows = list(history)
    known = {str(r["provider_match_id"]) for r in rows}
    fixtures = {identity(r) for r in rows}
    for group in state["days"].values():
        for r in group:
            mid = r["id"]
            native = str(r["source_match_id"])
            result = state["settlements"].get(mid)
            evidence = state.get("outcomes", {}).get(mid)
            if (not result or not evidence or r["status"] != "FINISHED" or native in known
                    or mid in state.get("schedule_changes", {}) or instant(evidence["observed_at"]) > now):
                continue
            saved = state["predictions"][mid]
            p = saved["payload"]
            scratch = InMemoryObjectStore()
            if (p["league"] != r["league_id"] or r["date"] != p["day"]
                    or any(p[s+"_team"] != r[s+"_team"] for s in ("home", "away"))
                    or instant(r["kickoff_time"]) != instant(p["kickoff"]) or evidence["score"] != r["score"]
                    or write(scratch, "prediction", p)[1] != saved
                    or settle(scratch, mid, evidence, now=now)[1] != result):
                raise ValueError("TRAINING_EVIDENCE_CONFLICT")
            fields = {field: tuple(evidence[field]) if market in result["payload"]["actual"] else None
                      for market, (field, _) in TECH.items()}
            row = dict(league=r["league_id"], date=r["date"], season=r["season"], provider_match_id=native,
                       home_provider_team_id=r["home_provider_team_id"], away_provider_team_id=r["away_provider_team_id"],
                       home_team=r["home_team"], away_team=r["away_team"], status="FINISHED",
                       regulation=tuple(evidence["score"]), kickoff_utc=instant(p["kickoff"]),
                       observed_at=instant(evidence["observed_at"]), **fields)
            if identity(row) not in fixtures:
                rows.append(row)
                known.add(native)
                fixtures.add(identity(row))
    return rows
