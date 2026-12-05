"""Fixture-scoped delivery of verified model records and descriptive previews."""
from collections import Counter
from time import monotonic

from botocore.exceptions import BotoCoreError, ClientError

from app.analysis import daily_prediction as model
from app.analysis.daily_preview import prepare_previews
from app.analysis.prediction_publication import publication_matches
from app.analysis.r2_match_analysis import ISTANBUL, cutoff_at
from app.api.daily_fixtures import fixture_pair
from app.jobs.daily_prediction_worker import archive_stamp, day_prefix, read_record
from app.jobs.european_league_r2 import LEAGUES, digest, source_block


def saved_records(reads, day, fixtures, now, load_publications):
    targets = {digest(row["id"].encode()): row for row in fixtures.values()}
    records, failed = {}, 0
    receipts = None
    prefix = day_prefix(day)
    for item in reads.list_objects_bounded(prefix, 100):
        match_key, _, _ = item.key.removeprefix(prefix).partition("/")
        fixture = targets.get(match_key.removeprefix("match="))
        if fixture is None or f"/model={model.VERSION}/" not in item.key:
            continue
        try:
            record, checksum = read_record(reads, item.key, info=item, packed_read=True, now=now)
            created = archive_stamp(record["created_at"])
            cutoff = archive_stamp(record["cutoff"])
            stored = archive_stamp(item.last_modified)
            observed = archive_stamp(record["source"]["observed_at"])
            kickoff = archive_stamp(fixture["kickoff_time"])
            # For date-only fixtures the start of the local day is the safe archival bound.
            bound = kickoff or cutoff_at(day)
            if (record["match_id"] != fixture["id"] or record["day"] != fixture["date"]
                    or record["season"] != fixture["season"] or record["league"] != fixture["league_id"]
                    or record["model_version"] != model.VERSION
                    or (record.get("prematch_evidence") and kickoff and kickoff > now
                        and record["source"]["revision"] != fixture.get("source_sha256"))
                    or fixture_pair(record, record["league"]) != fixture_pair(fixture, record["league"])
                    or not (cutoff and observed and created and stored and cutoff <= created <= now and created.replace(microsecond=0) <= stored <= now
                            and observed <= created < bound and stored < bound)
                    or (record["kickoff"] is not None and archive_stamp(record["kickoff"]) != kickoff)):
                raise ValueError("BULLETIN_SNAPSHOT_SCOPE_INVALID")
            published = False
            if kickoff and record["forecast"]["probabilities"]:
                if receipts is None:
                    receipts = {r["source_evidence"].get("prediction_key"): r
                                for r in load_publications().values()
                                if isinstance(r.get("source_evidence"), dict)}
                receipt = receipts.get(item.key)
                published = bool(receipt and publication_matches(
                    receipt, item.key, checksum, record, now, archived_at=stored, require_commit=True))
            result = bulletin_card(fixture, record, "", published=published, archived=True)
            previous = records.get(fixture["id"])
            if previous is None or (published, created) > (
                    previous[1], previous[0]):
                records[fixture["id"]] = (created, published, result)
        except (ValueError, TypeError, KeyError, AttributeError, RuntimeError, TimeoutError, BotoCoreError, ClientError):
            failed += 1
    return records, failed


def bulletin_card(fixture, record, status, *, published=False, archived=False):
    kickoff = archive_stamp(fixture["kickoff_time"])
    limitations = [] if kickoff else ["KICKOFF_UNKNOWN"]
    evidence = {
        "fixture_source": fixture["source"], "fixture_url": fixture["source_url"],
        "fixture_revision": fixture.get("source_revision"), "fixture_observed_at": fixture["source_observed_at"],
    }
    markets, probabilities, statistics, summary = {}, {}, [], None
    analysis_status = status
    if record:
        forecast = record["forecast"]
        status = forecast["status"]
        analysis_status = forecast["mode"]
        created = archive_stamp(record["created_at"])
        has_capture = bool(record.get("prematch_evidence") or published)
        if (has_capture and status == "CALIBRATED" and kickoff and created and created < kickoff
                and archive_stamp(record["kickoff"]) == kickoff):
            calibration = forecast["calibration"]["markets"]
            probabilities = {market: values for market, values in forecast["probabilities"].items()
                             if calibration.get(market, {}).get("passed") is True
                             and model.valid_market(market, values)}
            markets = {market: {"selection": max(values, key=values.get), "probability": max(values.values())}
                       for market, values in probabilities.items()}
        if status == "CALIBRATED" and not markets:
            status = "KICKOFF_UNVERIFIED" if has_capture else "MODEL_NOT_CALIBRATED"
        evidence.update(model_version=record["model_version"], input_sha256=record["input_sha256"],
                        observation_cutoff=record["cutoff"], generated_at=record["created_at"],
                        delivery="SNAPSHOT" if archived else "PREVIEW",
                        history_coverage=record.get("history_coverage"),
                        prematch_sha256=(record.get("prematch_evidence") or {}).get("sha256"),
                        calibration={market: forecast["calibration"]["markets"][market] for market in markets})
        windows = record.get("statistics", [])
        for team in windows:
            statistics.append({"team": team["team"], "windows": team["windows"],
                               "home": team["home"], "away": team["away"]})
        ai = record["ai"]
        if archived and ai["status"] == "AVAILABLE":
            statements = {item["id"]: item["text"] for item in record.get("evidence", [])}
            summary = next((line["text"] for line in ai["sections"].get("summary", [])
                            if line.get("evidence_id") in statements
                            and line.get("text") == statements[line["evidence_id"]]), None)
            if summary:
                evidence["ai_model"] = ai["model"]
        if not record["source"].get("observed_at"):
            limitations.append("FIXTURE_OBSERVATION_UNVERIFIED")
        if status == "KICKOFF_UNVERIFIED" and kickoff:
            limitations.append("PREMATCH_TIME_UNVERIFIED")
        limitations.append("SOURCE_REPORTED_SCORES")
    if status not in ("CALIBRATED", "KICKOFF_UNVERIFIED"):
        limitations.append(status)
    return {
        "match_id": fixture["id"], "league": fixture["league_id"], "season": fixture["season"],
        "day": fixture["date"], "home_team": fixture["home_team"], "away_team": fixture["away_team"],
        "source_match_id": fixture["source_match_id"], "kickoff": fixture["kickoff_time"],
        "status": fixture["status"], "prediction_status": status, "analysis_status": analysis_status,
        "publication_status": "PUBLISHED" if published and markets else "UNPUBLISHED",
        "display_status": ("PUBLISHED" if published else "CALIBRATED_PREVIEW") if markets else status,
        "markets": markets, "probabilities": probabilities, "probability_unit": "FRACTION",
        "ai_summary": summary, "evidence": evidence, "limitations": limitations, "statistics": statistics,
    }


def build_prediction_bulletin(store, reads, fixture_report, day, now, *, load_publications, clock):
    fixtures = {}
    for row in fixture_report["matches"]:
        if (row["date"] == day.isoformat() and row["season"] == fixture_report["season"]
                and row["league_id"] in LEAGUES and not source_block(row["league_id"], row["season"])):
            fixtures.setdefault(row["id"], row)
    failed = 0
    ledger_lookups = 0

    def look_up_publications():
        nonlocal ledger_lookups
        ledger_lookups += 1
        return load_publications()

    try:
        saved, failed = saved_records(reads, day, fixtures, now, look_up_publications) if fixtures else ({}, 0)
    except Exception:
        saved, failed = {}, 1

    started = monotonic()
    # Use a fresh clock after network I/O and only prepare rows missing a valid snapshot.
    as_of = clock()
    pending_fixtures = {**fixture_report, "matches": [row for key, row in fixtures.items() if key not in saved]}
    previews = prepare_previews(store, pending_fixtures, as_of, clock=clock, captured_only=True) if store is not None else {
        "records": [], "pending": [], "metrics": {"r2_history_requests": 0},
    }
    history_ops = Counter(previews["metrics"].get("r2_history_operations", {}))
    r2_operations = reads.calls + history_ops
    prepared = {record["match_id"]: record for record in previews["records"]}
    pending = {row["id"] for row in previews["pending"]}
    results = []
    for key, row in fixtures.items():
        if key in saved:
            results.append(saved[key][2])
        elif key in prepared:
            results.append(bulletin_card(row, prepared[key], ""))
        else:
            status = ("HISTORY_UNAVAILABLE" if key in pending or store is None else
                      "NO_PREMATCH_RECORD" if day < as_of.astimezone(ISTANBUL).date()
                      or row["score"] is not None or row["status"] not in ("SCHEDULED", "FIXTURE_ONLY")
                      or (row["kickoff_time"] and archive_stamp(row["kickoff_time"]) <= as_of)
                      else "AWAITING_ANALYSIS")
            results.append(bulletin_card(row, None, status))
    return {
        "day": day.isoformat(), "season": fixture_report["season"], "matches": results,
        "failures": fixture_report["failures"], "blocked_leagues": fixture_report["blocked_leagues"],
        "metrics": {
            **previews["metrics"], "r2_requests": r2_operations.total(),
            "r2_operations": {kind: r2_operations[kind] for kind in ("head", "list", "get")},
            "sql_ledger_lookups": ledger_lookups,
            "compute_ms": previews["metrics"].get("compute_ms", 0),
            "preview_ms": round((monotonic() - started) * 1000, 2),
            "snapshots_reused": len(saved), "snapshots_rejected": failed,
            "prediction_status_counts": dict(Counter(row["prediction_status"] for row in results)),
        },
    }
