"""Immutable local decision receipts. Older forecasts stay unclassified."""
from collections import Counter, defaultdict
from datetime import datetime


def stamp(value):
    t = datetime.fromisoformat(value)
    if t.utcoffset() is None:
        raise ValueError("PRIMARY_TIME")
    return t


def decision(saved, locked_at):
    p = saved["payload"]
    if not stamp(p["created_at"]) <= stamp(locked_at) < stamp(p["kickoff"]):
        raise ValueError("PRIMARY_NOT_PREMATCH")
    # Input distributions are validated by the prediction ledger. Resolve ties
    # deterministically, without consulting a settlement or later result.
    ranked = []
    for market, probs in p["forecast"]["output"].items():
        i = max(range(len(probs)), key=probs.__getitem__)
        ranked.append(dict(market=market, pick=i, probability=probs[i]))
    ranked.sort(key=lambda x: (-x["probability"], x["market"]))
    return dict(policy="top-probability-v1", prediction=saved["sha256"],
                match_id=p["match_id"], locked_at=locked_at,
                primary=ranked[0], alternatives=ranked[1:3])


def freeze(state, mid, now):
    saved = state["predictions"][mid]
    if mid != saved["payload"]["match_id"]:
        raise ValueError("PRIMARY_ID")
    if now >= stamp(saved["payload"]["kickoff"]):
        return
    entry = decision(saved, now.isoformat())
    if state.setdefault("primary_v10", {}).setdefault(mid, entry) != entry:
        raise ValueError("PRIMARY_CONFLICT")


def validate(state):
    for mid, entry in state.get("primary_v10", {}).items():
        if mid != entry["match_id"] or decision(state["predictions"][mid], entry["locked_at"]) != entry:
            raise ValueError("PRIMARY_CHANGED")


def totals(counts):
    n = counts["correct"] + counts["incorrect"]
    return dict(**{k: counts[k] for k in ("correct", "incorrect", "pending", "excluded", "legacy")},
                measured=n, accuracy=round(100 * counts["correct"] / n, 2) if n else None)


def summarize(state, records):
    """Use only window-filtered, two-source evaluations from v6610_learning."""
    validate(state)
    groups = defaultdict(Counter)
    for mid, results in records.items():
        counts = groups[state["predictions"][mid]["payload"]["league"]]
        entry = state.get("primary_v10", {}).get(mid)
        if entry is None:
            counts["legacy"] += 1
            continue
        choice = entry["primary"]
        result = results.get(choice["market"], {})
        if mid in state.get("schedule_changes", {}) or result.get("status") == "insufficient":
            counts["excluded"] += 1
        elif result.get("verified") is not True or result.get("status") not in ("correct", "incorrect"):
            counts["pending"] += 1
        else:
            if result["pick"] != choice["pick"] or result["actual"] is None:
                raise ValueError("PRIMARY_EVALUATION")
            status = "correct" if result["actual"] == choice["pick"] else "incorrect"
            if status != result["status"]:
                raise ValueError("PRIMARY_RESULT")
            counts[status] += 1
    return dict(overall=totals(sum(groups.values(), Counter())),
                leagues={league: totals(c) for league, c in sorted(groups.items())})
