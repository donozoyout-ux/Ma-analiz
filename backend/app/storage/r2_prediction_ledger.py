"""V6.5 isolated R2 prediction ledger. No SQL, provider requests or live writes.

Receipts demonstrate integrity in the rehearsal, not trusted wall-clock
publication or independently authenticated source evidence. Never publish these
records or include them in certified production performance.
"""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from math import isfinite
import json
import re
from zoneinfo import ZoneInfo

from app.analysis.local_calibration import Scores
from app.storage.r2 import InMemoryObjectStore
from app.storage.r2_persistent_store import PersistentObjectStore
from app.storage.r2_daily import canonical, instant

PREFIX = "v65/isolated-ledger/"
MARKETS = {"1X2": 3, "OVER_2_5": 2, "BTTS": 2, "CORNERS_OVER_9.5": 2,
           "YELLOW_CARDS_OVER_3.5": 2, "RED_CARDS_OVER_0.5": 2}
TECH = {"CORNERS_OVER_9.5": ("corners", 9), "YELLOW_CARDS_OVER_3.5": ("yellow_cards", 3),
        "RED_CARDS_OVER_0.5": ("red_cards", 0)}
IST = ZoneInfo("Europe/Istanbul")
MAX_BYTES = 128_000
MAX_RECORDS = 1000
HEX = re.compile(r"[a-f0-9]{64}")


def digest(value):
    return sha256(canonical(value)).hexdigest()


def require_hash(value):
    if not isinstance(value, str) or not HEX.fullmatch(value):
        raise ValueError("LEDGER_HASH_REQUIRED")


def require_text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        raise ValueError("LEDGER_IDENTITY_REQUIRED")


def validate_probabilities(output):
    if not isinstance(output, dict) or not output:
        raise ValueError("LEDGER_PROBABILITIES_REQUIRED")
    for market, p in output.items():
        if (market not in MARKETS or not isinstance(p, list) or len(p) != MARKETS[market]
                or any(type(v) not in (int, float) or not isfinite(v) or not 0 <= v <= 1 for v in p)
                or abs(sum(p) - 1) > 1e-8):
            raise ValueError("LEDGER_PROBABILITY_INVALID")


def key(kind, match_id):
    require_text(match_id)
    if kind not in {"prediction", "settlement"}:
        raise ValueError("LEDGER_KIND")
    return PREFIX + kind + "/" + sha256(match_id.encode()).hexdigest() + ".json"


def read(store, kind, match_id):
    path = key(kind, match_id)
    body = store.get_object_bounded(path, MAX_BYTES)
    info = store.head_object(path)
    if not info or info.size != len(body) or (info.metadata or {}).get("sha256") != sha256(body).hexdigest():
        raise ValueError("LEDGER_OBJECT_HASH")
    value = json.loads(body)
    if (value.get("kind") != kind or value.get("publishable") is not False
            or value.get("payload", {}).get("match_id") != match_id
            or value.get("sha256") != digest(value["payload"])
            or canonical(value) != body):
        raise ValueError("LEDGER_ENVELOPE")
    return value


def write(store, kind, payload):
    if not isinstance(store, (InMemoryObjectStore, PersistentObjectStore)):
        raise PermissionError("ISOLATED_LEDGER_ONLY")
    path = key(kind, payload["match_id"])
    value = {"kind": kind, "payload": payload, "sha256": digest(payload), "publishable": False}
    body = canonical(value)
    if len(body) > MAX_BYTES:
        raise ValueError("LEDGER_BYTE_LIMIT")
    try:
        store.put_object_if_absent(path, body, content_type="application/json",
                                   metadata={"sha256": sha256(body).hexdigest()})
        status = "CREATED"
    except FileExistsError:
        status = "UNCHANGED"
    saved = read(store, kind, payload["match_id"])
    if saved != value:
        raise ValueError("LEDGER_IMMUTABLE_CONFLICT")
    return status, saved


def capture(store, fixture, forecast, *, now):
    if now.utcoffset() is None:
        raise ValueError("LEDGER_CLOCK_REQUIRED")
    kickoff = instant(fixture["kickoff_time"])
    observed = instant(fixture["source_observed_at"])
    evidence_at = instant(forecast["evidence_observed_at"])
    if not observed <= now < kickoff or evidence_at > now:
        raise ValueError("LEDGER_PREMATCH_TIME")
    if kickoff.astimezone(IST).date().isoformat() != fixture["date"]:
        raise ValueError("LEDGER_DAY_CONFLICT")
    if fixture.get("status") not in {"SCHEDULED", "NOT_STARTED", "TIMED", "UPCOMING", "NS"} or fixture.get("schedule_conflict"):
        raise ValueError("LEDGER_FIXTURE_STATUS")
    if fixture.get("score") is not None:
        raise ValueError("LEDGER_RESULT_ALREADY_PRESENT")
    for field in ("id", "league_id", "home_team", "away_team"):
        require_text(fixture[field])
    if fixture["home_team"].casefold() == fixture["away_team"].casefold():
        raise ValueError("LEDGER_TEAM_CONFLICT")
    require_text(forecast["model"])
    for field in ("archive_sha256", "bulletin_sha256", "model_sha256"):
        require_hash(forecast[field])
    validate_probabilities(forecast["output"])
    payload = {"match_id": fixture["id"], "league": fixture["league_id"],
               "home_team": fixture["home_team"], "away_team": fixture["away_team"],
               "day": fixture["date"], "kickoff": kickoff.isoformat(),
               "created_at": now.astimezone(timezone.utc).isoformat(),
               "source_observed_at": observed.isoformat(), "forecast": forecast,
               "evidence": "ISOLATED_CLOCK_AND_CALLER_EVIDENCE"}
    return write(store, "prediction", payload)


def pair(value):
    if not isinstance(value, (list, tuple)) or len(value) != 2 or any(type(v) is not int or v < 0 for v in value):
        raise ValueError("LEDGER_SCORE_INVALID")
    return list(value)


def settle(store, match_id, outcome, *, now):
    if now.utcoffset() is None:
        raise ValueError("LEDGER_CLOCK_REQUIRED")
    pred = read(store, "prediction", match_id)
    p = pred["payload"]
    observed = instant(outcome["observed_at"])
    if not instant(p["created_at"]) < instant(p["kickoff"]) < observed <= now:
        raise ValueError("LEDGER_OUTCOME_TIME")
    for field in ("match_id", "league", "home_team", "away_team", "day"):
        if outcome.get(field) != p[field]:
            raise ValueError("LEDGER_OUTCOME_IDENTITY")
    if outcome.get("status") != "FINAL" or outcome.get("regulation_verified") is not True:
        raise ValueError("LEDGER_OUTCOME_EVIDENCE")
    score = pair(outcome["score"])
    receipts = outcome.get("source_receipts", [])
    if not isinstance(receipts, list) or len(receipts) != 2:
        raise ValueError("LEDGER_TWO_SOURCE_CLAIMS_REQUIRED")
    names, hashes = set(), set()
    for receipt in receipts:
        require_text(receipt["source"])
        require_hash(receipt["sha256"])
        if pair(receipt["score"]) != score or not instant(p["kickoff"]) < instant(receipt["observed_at"]) <= observed:
            raise ValueError("LEDGER_SOURCE_CONFLICT")
        names.add(receipt["source"].strip().casefold())
        hashes.add(receipt["sha256"])
    if len(names) != 2 or len(hashes) != 2:
        raise ValueError("LEDGER_TWO_SOURCE_CLAIMS_REQUIRED")
    h, a = score
    actual = {"1X2": 0 if h > a else 1 if h == a else 2, "OVER_2_5": int(h+a>2), "BTTS": int(h>0 and a>0)}
    # Technical claims require both source receipts to agree; missing fields stay pending.
    for market, (field, line) in TECH.items():
        value = outcome.get(field)
        if value is not None and all(r.get(field) is not None for r in receipts):
            values = pair(value)
            if any(pair(r[field]) != values for r in receipts):
                raise ValueError("LEDGER_TECHNICAL_CONFLICT")
            actual[market] = int(sum(values)>line)
    output = p["forecast"]["output"]
    validate_probabilities(output)
    measured = {m: actual[m] for m in output if m in actual}
    payload = {"match_id": match_id, "prediction_sha256": pred["sha256"], "outcome_sha256": digest(outcome),
               "observed_at": observed.isoformat(), "actual": measured,
               "missing_markets": sorted(set(output)-set(measured)),
               "evidence": "TWO_CALLER_SOURCE_CLAIMS_NOT_AUTHENTICATED"}
    return write(store, "settlement", payload)


def entries(store, kind):
    start = PREFIX + kind + "/"
    for obj in store.list_objects_bounded(start, MAX_RECORDS):
        body = store.get_object_bounded(obj.key, MAX_BYTES)
        value = json.loads(body)
        mid = value["payload"]["match_id"]
        if obj.key != key(kind, mid):
            raise ValueError("LEDGER_KEY_SCOPE")
        yield read(store, kind, mid)


def performance(store, *, now, days=30):
    if now.utcoffset() is None or days not in (7, 30, 90):
        raise ValueError("LEDGER_REPORT_WINDOW")
    start = now - timedelta(days=days)
    predictions = {e["payload"]["match_id"]: e for e in entries(store, "prediction")}
    settlements = {e["payload"]["match_id"]: e for e in entries(store, "settlement")}
    for mid, item in settlements.items():
        if mid not in predictions or item["payload"]["prediction_sha256"] != predictions[mid]["sha256"]:
            raise ValueError("LEDGER_SETTLEMENT_LINK")
    models, counts = {}, {"predictions": 0, "settled": 0, "pending": 0,
                          "partially_measured": 0, "evaluated_markets": 0}
    for mid, item in predictions.items():
        p = item["payload"]
        if not start <= instant(p["created_at"]) <= now:
            continue
        counts["predictions"] += 1
        settlement = settlements.get(mid)
        if settlement is None or instant(settlement["payload"]["observed_at"]) > now:
            counts["pending"] += 1
            continue
        s = settlement["payload"]
        counts["settled"] += 1
        counts["partially_measured"] += bool(s["missing_markets"])
        validate_probabilities(p["forecast"]["output"])
        scores = models.setdefault(p["forecast"]["model"], Scores())
        for market, actual in s["actual"].items():
            probs = p["forecast"]["output"][market]
            if type(actual) is not int or not 0 <= actual < len(probs):
                raise ValueError("LEDGER_ACTUAL_INVALID")
            scores.add(market, probs if market == "1X2" else probs[1], actual)
            counts["evaluated_markets"] += 1
    return {**counts, "days": days, "publishable": False, "promotion": "NO_GO",
            "models": [{"model": name, "publishable": False, "markets": score.report()}
                       for name, score in sorted(models.items())]}
