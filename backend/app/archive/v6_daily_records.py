"""Verified, append-only V6 operational records in their own R2 namespace."""
from datetime import date, timedelta
from hashlib import sha256
import json
import re

from app.analysis.local_calibration import Scores
from app.analysis.local_model_selection import GOALS, MARKETS
from app.jobs.v511_inventory import pair
from app.jobs.v6_prediction_ledger import canonical, key_for, validate_probs
from app.providers.result_sources import utc
from app.storage.r2 import parquet_bytes, parquet_row_count, parquet_rows

ROOT = "v6-daily/"
MAX_JSON = 262144
MAX_PARQUET = 1048576
HEX = re.compile(r"[0-9a-f]{64}")
METRICS = ("corners", "first_half_corners", "yellow_cards", "red_cards")


def digest(body):
    return sha256(body).hexdigest()


def read_checked(store, key, limit=MAX_JSON):
    if not key.startswith(ROOT):
        raise ValueError("RECORD_SCOPE")
    info = store.head_object(key)
    if info is None:
        return None, None
    if not 0 < info.size <= limit:
        raise ValueError("RECORD_SIZE")
    body = store.get_object_bounded(key, limit)
    if info.size != len(body) or (info.metadata or {}).get("sha256") != digest(body):
        raise ValueError("RECORD_HASH")
    return body, info


def put_checked(store, key, body, media, *, limit=MAX_JSON, accept_existing=False):
    if not key.startswith(ROOT) or not 0 < len(body) <= limit:
        raise ValueError("RECORD_SCOPE_OR_SIZE")
    metadata = {"sha256": digest(body)}
    if media == "application/vnd.apache.parquet":
        metadata["row-count"] = str(parquet_row_count(body))
    try:
        store.put_object_if_absent(key, body, content_type=media, metadata=metadata)
    except FileExistsError:
        pass
    saved, info = read_checked(store, key, limit)
    if saved is None or (not accept_existing and saved != body):
        raise ValueError("IMMUTABLE_RECORD_CONFLICT")
    return saved, info


def fixture_path(kind, day, fixture_id):
    return f"{ROOT}{kind}/date={date.fromisoformat(day).isoformat()}/{key_for(fixture_id)}.json"


def validate_final_evidence(record):
    start = utc(record.get("kickoff"))
    observed = utc(record.get("verified_at"))
    sources = record.get("sources", [])
    if (record.get("status") != "FINAL_VERIFIED" or start is None or observed is None or start >= observed
            or pair(record.get("score")) is None or len(sources) != 2
            or {e.get("provider") for e in sources} != {"openligadb", "openfootball"}
            or not all(HEX.fullmatch(e.get("sha256", "")) for e in sources)):
        raise ValueError("FINAL_EVIDENCE_REQUIRED")


def archive_final(store, record):
    validate_final_evidence(record)
    scope = ("fixture_id", "date", "league", "season", "kickoff", "home_team", "away_team", "score")
    key = fixture_path("proof", record["date"], record["fixture_id"])
    saved, _ = put_checked(store, key, canonical(record), "application/json", accept_existing=True)
    original = json.loads(saved)
    validate_final_evidence(original)
    if any(original.get(field) != record.get(field) for field in scope):
        raise ValueError("FINAL_REVISION_CONFLICT")
    # Keep pair columns typed even when this batch has no observed value.
    row = {**original, "evidence_sha256": digest(saved)}
    for field in ("score", "half_time", *METRICS):
        values = pair(row.pop(field, None)) or (None, None)
        row[f"home_{field}"], row[f"away_{field}"] = values
    season, league, day = (original[field] for field in ("season", "league", "date"))
    if not re.fullmatch(r"[0-9]{4}-[0-9]{4}", season) or not re.fullmatch(r"[a-z0-9.]+", league):
        raise ValueError("FINAL_PARTITION_SCOPE")
    part = f"{ROOT}archive/season={season}/league={league}/date={day}/{key_for(original['fixture_id'])}"
    manifest_key = part + ".json"
    existing, _ = read_checked(store, manifest_key)
    if existing is not None:
        verified = read_final(store, manifest_key)
        if verified["evidence_sha256"] != digest(saved):
            raise ValueError("FINAL_MANIFEST_CONFLICT")
        return json.loads(existing)
    payload = parquet_bytes([row])
    checksum = digest(payload)
    parquet_key = f"{part}-{checksum}.parquet"
    put_checked(store, parquet_key, payload, "application/vnd.apache.parquet", limit=MAX_PARQUET)
    manifest = {"kind": "v6-daily-final", "key": parquet_key, "sha256": checksum, "rows": 1,
                "bytes": len(payload), "fixture_id": original["fixture_id"], "evidence_sha256": digest(saved)}
    put_checked(store, manifest_key, canonical(manifest), "application/json")
    read_final(store, manifest_key)
    return manifest


def read_final(store, manifest_key):
    raw, _ = read_checked(store, manifest_key)
    if raw is None:
        raise ValueError("FINAL_MANIFEST_MISSING")
    m = json.loads(raw)
    checksum = m.get("sha256", "")
    if (m.get("kind") != "v6-daily-final" or m.get("rows") != 1 or not HEX.fullmatch(checksum)
            or m.get("key") != f"{manifest_key.removesuffix('.json')}-{checksum}.parquet"):
        raise ValueError("FINAL_MANIFEST_SCOPE")
    data, info = read_checked(store, m["key"], MAX_PARQUET)
    if (data is None or len(data) != m["bytes"] or digest(data) != checksum
            or (info.metadata or {}).get("row-count") != "1" or parquet_row_count(data) != 1):
        raise ValueError("FINAL_PARQUET_RECEIPT")
    row, = parquet_rows(data)
    expected = (f"{ROOT}archive/season={row['season']}/league={row['league']}/date={row['date']}/"
                f"{key_for(row['fixture_id'])}.json")
    if (expected != manifest_key or row["fixture_id"] != m["fixture_id"]
            or row["evidence_sha256"] != m["evidence_sha256"]):
        raise ValueError("FINAL_PARQUET_SCOPE")
    row["score"] = [row["home_score"], row["away_score"]]
    validate_final_evidence(row)
    return row


def capture_prediction(store, fixture, analysis, tournament, archive_hash, *, now):
    kickoff = utc(fixture.get("kickoff"))
    observed = utc(fixture.get("observed_at"))
    if (kickoff is None or observed is None or not observed <= now < kickoff - timedelta(seconds=30)
            or fixture.get("status") != "SCHEDULED"):
        return "KICKOFF_UNPROVEN_OR_PASSED"
    if tournament.get("strict_as_of") is not True or tournament.get("publishable") is not True:
        return "STRICT_MODEL_GATE_CLOSED"
    if analysis.get("model_cutoff") != fixture["date"] or not HEX.fullmatch(archive_hash):
        return "MODEL_CUTOFF_OR_ARCHIVE_UNPROVEN"
    markets = {}
    allowed = {*GOALS, *(f"{field.upper()}_OVER_{line}.5" for field, line in MARKETS.items())}
    for market, output in analysis["hybrid"].items():
        if market not in allowed:
            continue
        decision = tournament.get("markets", {}).get(market, {})
        if (decision.get("decision") != "PUBLICATION_APPROVED" or not output.get("probabilities")
                or output.get("model") != decision.get("selected_for_preview")):
            continue
        validate_probs(market, output["probabilities"])
        markets[market] = {"model": output["model"], "probabilities": output["probabilities"]}
    if not markets:
        return "NO_ELIGIBLE_MODELS"
    key = fixture_path("predictions", fixture["date"], fixture["id"])
    model_receipt = {k: tournament.get(k) for k in ("validation_start", "holdout_start", "markets")}
    record = {"kind": "v6-daily-prediction", "fixture_id": fixture["id"], "league": fixture["league"],
              "date": fixture["date"], "kickoff": kickoff.isoformat(), "captured_at": now.isoformat(),
              "fixture_sha256": digest(canonical(fixture)), "archive_sha256": archive_hash,
              "model_sha256": digest(canonical(model_receipt)), "model_cutoff": analysis["model_cutoff"],
              "markets": markets}
    body, info = put_checked(store, key, canonical(record), "application/json", accept_existing=True)
    validate_prediction(body, info, fixture_id=fixture["id"], kickoff=kickoff)
    return "VERIFIED_PREMATCH"


def validate_prediction(body, info, *, fixture_id=None, kickoff=None):
    record = json.loads(body)
    recorded_kickoff = utc(record["kickoff"])
    stored, captured = utc(info.last_modified), utc(record["captured_at"])
    if (record.get("kind") != "v6-daily-prediction" or (fixture_id is not None and record["fixture_id"] != fixture_id)
            or (kickoff is not None and recorded_kickoff != kickoff)
            or recorded_kickoff is None or captured is None or stored is None
            or not captured.replace(microsecond=0) <= stored < recorded_kickoff):
        raise ValueError("IMMUTABLE_PREMATCH_TIME_EVIDENCE")
    for market, model in record["markets"].items():
        validate_probs(market, model["probabilities"])
    return record


def settle_prediction(store, final):
    key = fixture_path("predictions", final["date"], final["fixture_id"])
    body, info = read_checked(store, key)
    if body is None:
        return False
    p = validate_prediction(body, info, fixture_id=final["fixture_id"], kickoff=utc(final["kickoff"]))
    if p["league"] != final["league"] or p["date"] != final["date"]:
        raise ValueError("SETTLEMENT_FIXTURE_SCOPE")
    h, a = final["score"]
    actual = {"1X2": 0 if h > a else 1 if h == a else 2,
              "OVER_2_5": int(h + a > 2), "BTTS": int(bool(h and a))}
    actual.update({f"{field.upper()}_OVER_{line}.5": int(sum(values) > line)
                   for field, line in MARKETS.items()
                   if (values := pair([final.get(f"home_{field}"), final.get(f"away_{field}")])) is not None})
    evaluated = {}
    for market, model in p["markets"].items():
        if market in actual:
            evaluated[market] = {**model, "actual": actual[market]}
    out = {"fixture_id": final["fixture_id"], "date": final["date"], "prediction_sha256": digest(body),
           "final_sha256": final["evidence_sha256"], "evaluated": evaluated,
           "pending_markets": sorted(p["markets"].keys() - evaluated.keys())}
    put_checked(store, fixture_path("settlements", final["date"], final["fixture_id"]),
                canonical(out), "application/json")
    return True


def performance(settlements, today):
    output = {}
    for days in (7, 30, 90):
        scores, pending = Scores(), 0
        for item in settlements:
            elapsed = (today - date.fromisoformat(item["date"])).days
            if not 0 <= elapsed < days:
                continue
            pending += len(item["pending_markets"])
            for market, result in item["evaluated"].items():
                p = result["probabilities"]
                scores.add(f"{market}:{result['model']}", p if market == "1X2" else p[1], result["actual"])
        output[str(days)] = {"markets": scores.report(), "unscored_markets": pending}
    return output
