"""Content-addressed point-in-time evidence for the existing Poisson model."""
from datetime import date, datetime
import json
from math import isfinite

from app.analysis import advanced_match_analysis as descriptive, daily_prediction as model
from app.analysis.r2_match_analysis import ISTANBUL, cutoff_at, team_key
from app.api.european_league_r2 import observed_at
from app.api.r2_daily_bulletin import _season
from app.jobs.daily_analysis_snapshot import HEX_SHA, canonical
from app.jobs.es_en_season_r2 import archive_match_id
from app.jobs.european_league_r2 import BUCKET, digest, prefix_for, source_block, source_versions
from app.providers.openligadb import ATTRIBUTION, LICENCE, LICENCE_URL
from app.storage.r2 import InMemoryObjectStore, R2ObjectStore

EVIDENCE = "prematch-evidence/v1"
SETTLEMENT = "prematch-settlement/v1"
PROTOCOL = "captured-holdout-60-40-v1"
MAX_BYTES = 512 * 1024
TIMED_SOURCE = "https://api.openligadb.de/getmatchdata/bl1/2026"


def stamp(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not model.ordered_time(value):
        raise ValueError("PREMATCH_TIME_UNVERIFIED")
    return value


def fingerprint(value):
    return digest(canonical(value))


def is_sha(value):
    return isinstance(value, str) and bool(HEX_SHA.fullmatch(value))


def scope_prefix(namespace, league, season, day=None):
    prefix = f"{namespace}/season={season}/league={league}/"
    return prefix if day is None else f"{prefix}date={day}/"


def fixture_identity(row, *, final=False):
    league, season, day = row["league_id"], row["season"], date.fromisoformat(row["date"])
    if _season(day) != season or source_block(league, season):
        raise ValueError("PREMATCH_SOURCE_BLOCKED")
    kickoff = stamp(row.get("kickoff_time"))
    if kickoff.astimezone(ISTANBUL).date() != day:
        raise ValueError("PREMATCH_KICKOFF_DAY_MISMATCH")
    native = row["source_match_id"]
    if (league, row.get("source"), row.get("source_url"), row.get("licence"), row.get("licence_url")) != (
            "de.bl1", "OpenLigaDB", TIMED_SOURCE, LICENCE, LICENCE_URL):
        raise ValueError("PREMATCH_TIMED_SOURCE_NOT_APPROVED")
    if (not isinstance(native, str) or not native.isascii() or not native.isdecimal()
            or not is_sha(row.get("source_sha256")) or row["source_sha256"] != row.get("source_revision")):
        raise ValueError("PREMATCH_SOURCE_PAYLOAD_UNVERIFIED")
    link = row.get("identity_source")
    if row["id"] != f"openligadb:{native}":
        if not link or not is_sha(link.get("sha256")) or not any(
                (pin.revision, pin.url, pin.licence) == (link["revision"], link["url"], link["licence"])
                and archive_match_id(pin, link["native_id"]) == row["id"]
                for pin in source_versions(league, season)):
            raise ValueError("PREMATCH_MATCH_ID_INVALID")
    elif link is not None or row.get("archive_day") is not None:
        raise ValueError("PREMATCH_MATCH_ID_INVALID")
    if not team_key(row["home_team"]) or team_key(row["home_team"]) == team_key(row["away_team"]) or not team_key(row["away_team"]):
        raise ValueError("PREMATCH_TEAM_IDENTITY_INVALID")
    if (not final and (row["status"] != "SCHEDULED" or row["score"] is not None)
            or final and (row["status"] != "FINISHED" or not valid_score(row["score"]))):
        raise ValueError("PREMATCH_FIXTURE_STATUS_INVALID")
    result = {key: row[key] for key in ("id", "league_id", "season", "date", "source", "source_url",
                                       "source_match_id", "source_revision", "source_sha256", "licence",
                                       "licence_url", "home_team", "away_team", "status", "score")}
    return {**result, "kickoff_time": kickoff.isoformat(), "archive_day": row.get("archive_day"),
            "identity_source": link, "attribution": ATTRIBUTION, "reuse_policy": "ODBL_ATTRIBUTION_AND_SHARE_ALIKE"}


def valid_score(score):
    return isinstance(score, (list, tuple)) and len(score) == 2 and all(type(n) is int and n >= 0 for n in score)


def evidence_key(record):
    fixture = record["inputs"]["fixture"]
    return (scope_prefix(EVIDENCE, fixture["league_id"], fixture["season"], fixture["date"])
            + f"match={digest(fixture['id'].encode())}/model={model.VERSION}/source={record['input_sha256']}.json")


def training_rows(identity):
    return [{**row, "observed_at": stamp(row["observed_at"])} for row in identity["training"]]


def profile_samples(rows, fixture):
    output = {}
    for side in ("home", "away"):
        team = team_key(fixture[f"{side}_team"])
        recent = [row for row in rows if team in (team_key(row["home_team"]), team_key(row["away_team"]))]
        output[side] = {
            "windows": {str(n): [row["id"] for row in recent[:n]] for n in descriptive.WINDOWS},
            "venue": {kind: [row["id"] for row in recent if team_key(row[f"{kind}_team"]) == team][:5]
                      for kind in ("home", "away")},
        }
    return output


def approved_calibration(report, league, cutoff):
    """Gate the frozen calibration report independently of the producer's passed flag."""
    if (report["protocol"], report["league"], report["model"]) != (PROTOCOL, league, model.VERSION):
        raise ValueError("PREMATCH_CALIBRATION_SCOPE_INVALID")
    split = (report["training_start"], report["training_end"], report["holdout_start"], report["holdout_end"])
    if any(split):
        if (not all(split) or not split[0] <= split[1] < split[2] <= split[3]
                or any(date.fromisoformat(day).isoformat() != day for day in split)):
            raise ValueError("PREMATCH_CALIBRATION_SPLIT_INVALID")
    elif report["evaluated"]:
        raise ValueError("PREMATCH_CALIBRATION_SPLIT_INVALID")
    if report["holdout_end"] and report["holdout_end"] >= cutoff.astimezone(ISTANBUL).date().isoformat():
        raise ValueError("PREMATCH_CALIBRATION_AFTER_CUTOFF")
    if report["available_at"] and stamp(report["available_at"]) > cutoff:
        raise ValueError("PREMATCH_CALIBRATION_AFTER_CUTOFF")
    receipts = report["sample_receipts"]
    if (len(receipts) != report["evaluated"] or report["eligible_snapshots"] < len(receipts)
            or len(set(receipts)) != len(receipts)
            or not all(is_sha(item) for item in receipts)):
        raise ValueError("PREMATCH_CALIBRATION_RECEIPTS_INVALID")
    for market, scores in report["markets"].items():
        if market not in model.MARKETS or scores["n"] != len(receipts):
            raise ValueError("PREMATCH_CALIBRATION_SAMPLE_INVALID")
        counts = scores["outcomes"]
        checks = ("calibration_error", "brier", "baseline_brier", "log_loss", "baseline_log_loss")
        if (not set(counts).issubset(model.MARKETS[market]) or sum(counts.values()) != scores["n"]
                or any(type(n) is not int or n < 0 for n in counts.values())
                or any(type(scores[key]) not in (int, float) or not isfinite(scores[key]) or scores[key] < 0
                       for key in checks)):
            raise ValueError("PREMATCH_CALIBRATION_METRICS_INVALID")
        passed = (scores["n"] >= model.MIN_HOLDOUT and report["available_at"] is not None
                  and all(counts.get(key, 0) >= model.MIN_OUTCOMES for key in model.MARKETS[market])
                  and scores["calibration_error"] <= model.MAX_CALIBRATION_ERROR
                  and scores["brier"] <= scores["baseline_brier"] and scores["log_loss"] <= scores["baseline_log_loss"])
        if scores["passed"] is not passed:
            raise ValueError("PREMATCH_CALIBRATION_GATE_MISMATCH")
    return report


def make_snapshot(fixture, history, *, cutoff, calibration, clock):
    identity = fixture_identity(fixture)
    cutoff = cutoff.astimezone(ISTANBUL)
    rows = model.known_before(history, identity, cutoff, require_evidence=True)
    refs = {}
    training = []
    for row in rows:
        receipt = row.get("archive_receipt") or row.get("history_proof")
        if not receipt:
            raise ValueError("PREMATCH_TRAINING_RECEIPT_MISSING")
        ref = fingerprint(receipt)
        refs[ref] = receipt
        training.append({**{key: row[key] for key in ("id", "league", "season", "date", "home_team", "away_team", "regulation")},
                         "observed_at": row["observed_at"].isoformat(), "receipt": ref,
                         "half_time": row.get("half_time"), "source_url": row["source_url"]})
    inputs = {"fixture": identity, "model": model.VERSION, "cutoff": cutoff.isoformat(), "training": training,
              "history_receipts": refs, "calibration": approved_calibration(calibration, identity["league_id"], cutoff)}
    comparison = descriptive.compare(rows, identity["home_team"], identity["away_team"], cutoff, True, 10)
    forecast = model.statistical_only(rows, identity, cutoff, calibration=calibration)
    return {"schema": EVIDENCE, "input_sha256": fingerprint(inputs), "inputs": inputs,
            "source_observed_at": fixture["source_observed_at"], "created_at": clock().isoformat(),
            "statistics": comparison["teams"], "samples": profile_samples(rows, identity),
            "forecast": {key: forecast[key] for key in ("mode", "status", "coverage")}}


def verified_json(store, key, *, expected_sha=None):
    if hasattr(store, "get_object_with_info"):
        body, info = store.get_object_with_info(key, MAX_BYTES)
    else:
        info = store.head_object(key)
        if info is None:
            raise FileNotFoundError(key)
        body = store.get_object_bounded(key, MAX_BYTES)
    checksum = digest(body)
    upper_bound = observed_at(info)
    if (not upper_bound or not 0 < len(body) == info.size <= MAX_BYTES
            or checksum != (info.metadata or {}).get("sha256") or (expected_sha and checksum != expected_sha)):
        raise ValueError("PREMATCH_READBACK_INVALID")
    return json.loads(body), {"key": key, "sha256": checksum, "archived_at": upper_bound.isoformat(),
                              "last_modified": info.last_modified.isoformat()}


def valid_history_receipt(game, receipt, pins):
    if stamp(receipt["observed_at"]) != game["observed_at"]:
        return False
    if "objects" in receipt:
        return bool(receipt["objects"]) and any(
            pin.revision == receipt["revision"] and all(key.startswith(prefix_for(pin).removesuffix("daily"))
                                                        and is_sha(checksum) for key, checksum in receipt["objects"])
            for pin in pins)
    return any((pin.revision, pin.url, pin.licence, pin.licence_url) == (
        receipt["revision"], game["source_url"], receipt["licence"], receipt["licence_url"])
        and receipt["manifest_key"].startswith(f"{prefix_for(pin)}/manifests/{game['date']}")
        and receipt["parquet_key"].startswith(f"{prefix_for(pin)}/date={game['date']}/")
        and is_sha(receipt["manifest_sha256"]) and is_sha(receipt["parquet_sha256"]) for pin in pins)


def validate_snapshot(record, key, now, *, receipt=None):
    inputs = record["inputs"]
    row = fixture_identity(inputs["fixture"])
    kickoff, cutoff, created, observation = map(stamp, (
        row["kickoff_time"], inputs["cutoff"], record["created_at"], record["source_observed_at"]))
    if (row != inputs["fixture"] or record["schema"] != EVIDENCE or inputs["model"] != model.VERSION
            or record["input_sha256"] != fingerprint(inputs) or key != evidence_key(record)
            or not observation <= created <= now or not cutoff <= created < kickoff
            or cutoff > cutoff_at(date.fromisoformat(row["date"]))):
        raise ValueError("PREMATCH_SNAPSHOT_TIME_OR_IDENTITY_INVALID")
    if receipt is not None:
        stored = stamp(receipt["archived_at"])
        if not created <= stored < kickoff or stored > now:
            raise ValueError("PREMATCH_STORAGE_TIME_UNVERIFIED")
    refs = inputs["history_receipts"]
    training = training_rows(inputs)
    ids = [game["id"] for game in training]
    league = row["league_id"]
    cutoff = cutoff.astimezone(ISTANBUL)
    pins = {season: source_versions(league, season) for season in {game["season"] for game in training}}
    if (len(ids) != len(set(ids)) or set(refs) != {game["receipt"] for game in training}
            or any(fingerprint(receipt) != ref for ref, receipt in refs.items())
            or any(game["league"] != league or _season(date.fromisoformat(game["date"])) != game["season"]
                   or not valid_score(game["regulation"])
                   or not valid_history_receipt(game, refs[game["receipt"]], pins[game["season"]]) for game in training)
            or training != model.known_before(training, row, cutoff, require_evidence=True)):
        raise ValueError("PREMATCH_TRAINING_SCOPE_INVALID")
    calibration = approved_calibration(inputs["calibration"], league, cutoff)
    stats = descriptive.compare(training, row["home_team"], row["away_team"], cutoff, True, 10)
    forecast = model.statistical_only(training, row, cutoff, calibration=calibration)
    if (record["samples"] != profile_samples(training, row) or record["statistics"] != stats["teams"]
            or record["forecast"] != {key: forecast[key] for key in ("mode", "status", "coverage")}):
        raise ValueError("PREMATCH_DERIVED_EVIDENCE_INVALID")


def read_snapshot(store, key, now, *, expected_sha=None):
    row, receipt = verified_json(store, key, expected_sha=expected_sha)
    validate_snapshot(row, key, now, receipt=receipt)
    return row, receipt


def immutable_write(store, key, record, *, approved_write=None):
    body = canonical(record)
    checksum = digest(body)
    if type(store) is not InMemoryObjectStore:
        # An external operator must approve the exact key and bytes. The worker and its
        # workflow only accept an in-memory destination and never supply this approval.
        if (not isinstance(store, R2ObjectStore) or store.bucket != BUCKET
                or approved_write != fingerprint({"key": key, "sha256": checksum})):
            raise PermissionError("PREMATCH_ARCHIVE_WRITE_NOT_APPROVED")
    if len(body) > MAX_BYTES:
        raise ValueError("PREMATCH_OBJECT_TOO_LARGE")
    try:
        store.put_object_if_absent(key, body, content_type="application/json", metadata={"sha256": checksum})
        return True
    except FileExistsError:
        return False


def check_same_snapshot(stored, proposed):
    changing = {"created_at", "source_observed_at"}
    if canonical({k: v for k, v in stored.items() if k not in changing}) != canonical({
            k: v for k, v in proposed.items() if k not in changing}):
        raise ValueError("PREMATCH_SNAPSHOT_CONTENT_CONFLICT")


def save_snapshot(store, record, *, clock, approved_write=None):
    key = evidence_key(record)
    validate_snapshot(record, key, clock())
    created = immutable_write(store, key, record, approved_write=approved_write)
    verified, receipt = read_snapshot(store, key, clock())
    check_same_snapshot(verified, record)
    return verified, receipt, created

def settlement_key(record):
    fixture = record["fixture"]
    return (scope_prefix(SETTLEMENT, fixture["league_id"], fixture["season"], fixture["date"])
            + f"match={digest(fixture['id'].encode())}/evidence={record['evidence_sha256']}.json")


def match_signature(row):
    return (row["id"], row["league_id"], row["season"], row["source_match_id"], stamp(row["kickoff_time"]),
            team_key(row["home_team"]), team_key(row["away_team"]))


def make_settlement(receipt, fixture, archive_row):
    final = fixture_identity(fixture, final=True)
    proof = archive_row["archive_receipt"]
    return {"schema": SETTLEMENT, "fixture": final, "source_observed_at": fixture["source_observed_at"],
            "evidence_key": receipt["key"], "evidence_sha256": receipt["sha256"],
            "result_archive": {"proof": proof, "id": archive_row["id"], "league": archive_row["league"],
                               "season": archive_row["season"], "date": archive_row["date"],
                               "home_team": archive_row["home_team"], "away_team": archive_row["away_team"],
                               "score": archive_row["regulation"]}}


def check_settlement(record, key, evidence, now):
    past = evidence["inputs"]["fixture"]
    final = fixture_identity(record["fixture"], final=True)
    result = record["result_archive"]
    proof = result["proof"]
    kickoff = stamp(final["kickoff_time"])
    if (record["schema"] != SETTLEMENT or settlement_key(record) != key
            or record["evidence_key"] != evidence_key(evidence) or record["evidence_sha256"] != fingerprint(evidence)
            or final != record["fixture"] or match_signature(past) != match_signature(final)
            or not past["archive_day"] or result["date"] != past["archive_day"]
            or (result["id"], result["league"], result["season"]) != (
                past["id"], past["league_id"], past["season"])
            or (team_key(result["home_team"]), team_key(result["away_team"])) != (
                team_key(final["home_team"]), team_key(final["away_team"]))
            or not valid_score(result["score"]) or list(result["score"]) != list(final["score"])
            or not kickoff < stamp(record["source_observed_at"]) <= now
            or not kickoff < stamp(proof["observed_at"]) <= now
            or not is_sha(proof["parquet_sha256"]) or not is_sha(proof["manifest_sha256"])):
        raise ValueError("PREMATCH_SETTLEMENT_UNVERIFIED")
    if not any((pin.url, pin.revision, pin.licence, pin.licence_url) == (
            proof["source_url"], proof["revision"], proof["licence"], proof["licence_url"])
            for pin in source_versions(final["league_id"], final["season"])):
        raise ValueError("PREMATCH_SETTLEMENT_SOURCE_NOT_APPROVED")


def read_settlement(store, key, now, *, verified_result=None):
    record, receipt = verified_json(store, key)
    evidence, original = read_snapshot(store, record["evidence_key"], now, expected_sha=record["evidence_sha256"])
    check_settlement(record, key, evidence, now)
    if verified_result is not None:
        expected = record["result_archive"]
        source_row = verified_result(expected)
        if (source_row is None or source_row["archive_receipt"] != expected["proof"]
                or source_row["regulation"] != expected["score"]):
            raise ValueError("PREMATCH_SETTLEMENT_ARCHIVE_CHANGED")
    available = stamp(receipt["archived_at"])
    if not max(stamp(record["source_observed_at"]), stamp(record["result_archive"]["proof"]["observed_at"])) <= available <= now:
        raise ValueError("PREMATCH_SETTLEMENT_STORAGE_TIME_INVALID")
    return evidence, original, record, receipt


def save_settlement(output, record, evidence, *, clock, approved_write=None):
    key = settlement_key(record)
    check_settlement(record, key, evidence, clock())
    created = immutable_write(output, key, record, approved_write=approved_write)
    stored, receipt = verified_json(output, key)
    check_settlement(stored, key, evidence, clock())
    available = stamp(receipt["archived_at"])
    if not max(stamp(stored["source_observed_at"]), stamp(stored["result_archive"]["proof"]["observed_at"])) <= available <= clock():
        raise ValueError("PREMATCH_SETTLEMENT_STORAGE_TIME_INVALID")
    # A retry can observe the same final again. A corrected result must not silently replace it.
    signature = lambda row: (row["evidence_key"], match_signature(row["fixture"]), list(row["fixture"]["score"]))
    if signature(stored) != signature(record):
        raise ValueError("PREMATCH_SETTLEMENT_CONTENT_CONFLICT")
    return receipt, created


def calibration_report(league, settled, cutoff):
    """Replay the frozen inputs. A holdout row never trains another holdout row."""
    eligible = {}
    provider_ids = {}
    for snapshot, archived, final, receipt in settled:
        fixture = snapshot["inputs"]["fixture"]
        if (fixture["league_id"] != league or stamp(receipt["archived_at"]) >= cutoff
                or fixture["date"] >= cutoff.astimezone(ISTANBUL).date().isoformat()):
            continue
        identity = fixture["id"]
        native = fixture["source_match_id"]
        if provider_ids.setdefault(native, identity) != identity:
            raise ValueError("PREMATCH_CALIBRATION_ID_CONFLICT")
        previous = eligible.get(identity)
        if previous and previous[2]["fixture"]["score"] != final["fixture"]["score"]:
            raise ValueError("PREMATCH_CALIBRATION_SCORE_CONFLICT")
        if not previous or (stamp(archived["archived_at"]), archived["key"]) < (
                stamp(previous[1]["archived_at"]), previous[1]["key"]):
            eligible[identity] = (snapshot, archived, final, receipt)
    dates = sorted({sample[0]["inputs"]["fixture"]["date"] for sample in eligible.values()})
    split = dates[len(dates) * 3 // 5] if len(dates) >= 2 else None
    samples = {market: [] for market in model.MARKETS}
    baselines = {market: [] for market in model.MARKETS}
    used = []
    if split:
        for snapshot, _, final, receipt in sorted(eligible.values(), key=lambda sample: (
                sample[0]["inputs"]["fixture"]["date"], sample[0]["inputs"]["fixture"]["id"])):
            inputs = snapshot["inputs"]
            fixture = inputs["fixture"]
            if fixture["date"] < split:
                continue
            train = [row for row in training_rows(inputs) if row["date"] < split]
            _, means = model.fit(train, fixture)
            if means is None:
                continue
            used.append(receipt)
            outcomes = model.settled_outcomes(final["fixture"]["score"])
            for market, values in model.market_probabilities(*means).items():
                samples[market].append((values, outcomes[market]))
                baselines[market].append((model.frequency_baseline(train, market), outcomes[market]))
    return {"protocol": PROTOCOL, "league": league, "model": model.VERSION,
            "training_start": dates[0] if split else None,
            "training_end": max((day for day in dates if split and day < split), default=None),
            "holdout_start": split, "holdout_end": dates[-1] if split else None,
            "eligible_snapshots": len(eligible), "evaluated": len(used),
            "available_at": max((stamp(item["archived_at"]) for item in used), default=cutoff).isoformat() if used else None,
            "sample_receipts": [item["sha256"] for item in used],
            "markets": model.calibration_metrics(samples, baselines)}


def projection(snapshot, receipt):
    from app.jobs.daily_prediction_worker import describe

    inputs = snapshot["inputs"]
    fixture = inputs["fixture"]
    rows = training_rows(inputs)
    forecast = model.statistical_only(rows, fixture, stamp(inputs["cutoff"]), calibration=inputs["calibration"])
    return {"match_id": fixture["id"], "day": fixture["date"], "league": fixture["league_id"],
            "season": fixture["season"], "home_team": fixture["home_team"], "away_team": fixture["away_team"],
            "kickoff": fixture["kickoff_time"], "historical": False, "created_at": snapshot["created_at"],
            "cutoff": inputs["cutoff"], "model_version": model.VERSION, "input_sha256": snapshot["input_sha256"],
            "source": {"observed_at": snapshot["source_observed_at"], "revision": fixture["source_revision"],
                       "licence": fixture["licence"], "source_url": fixture["source_url"]},
            "training_ids": [row["id"] for row in rows], "statistics": snapshot["statistics"], "forecast": forecast,
            "evidence": describe({"analysis": {"report": {"teams": snapshot["statistics"]}}}, forecast),
            "prematch_evidence": {"key": receipt["key"], "sha256": receipt["sha256"]},
            "publication_status": "UNPUBLISHED", "ai": {"status": "NOT_REQUESTED", "reason": "PREMATCH_DRY_RUN"}}
