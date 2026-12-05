"""Read verified fixtures and prepare immutable, unpublished daily model records."""
from argparse import ArgumentParser
from collections import Counter
from contextlib import nullcontext
from datetime import date, datetime
from pathlib import Path
import json
import os

from botocore.config import Config
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import text

from app.analysis import daily_prediction as model
from app.analysis.ai import create_ai_provider
from app.analysis.groq import GroqError
from app.analysis.r2_match_analysis import ISTANBUL, cutoff_at, deduplicate, team_key
from app.api.european_league_r2 import read_season
from app.api.r2_daily_bulletin import LEAGUES as LEAGUE_NAMES, _season, read_day
from app.core.config import Settings
from app.jobs.daily_analysis_snapshot import HEX_SHA, canonical, read_daily_snapshot, save_snapshot, snapshot_key
from app.jobs.daily_analysis_worker import ArchiveReads, MAX_MATCHES, MAX_READS, build_analysis_entry
from app.jobs.es_en_season_r2 import archive_verified
from app.jobs.european_league_r2 import BUCKET, LEAGUES, SEASONS, digest, source_block, source_for, source_versions
from app.jobs.retention import storage_session
from app.storage.r2 import InMemoryObjectStore, R2ObjectStore, same_list_receipt

MAX_RECORD_BYTES = 512 * 1024
MAX_AI_CALLS = 5
CALIBRATION_PROTOCOL = "blocked-season-holdout-60-40"
SOURCE_NAMES = {**LEAGUE_NAMES, "tr.1": "Süper Lig"}


class EvidenceSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    summary: list[str] = Field(min_length=1, max_length=2)
    home_advantages: list[str] = Field(max_length=3)
    away_advantages: list[str] = Field(max_length=3)
    goals: list[str] = Field(max_length=3)
    risks: list[str] = Field(max_length=3)
    evidence: list[str] = Field(max_length=4)
    warnings: list[str] = Field(max_length=3)


def commentary(provider, evidence):
    # Groq selects grounded Turkish statements. Free text from the model is never rendered.
    if provider is None:
        return {"status": "AI_UNAVAILABLE", "reason": "NOT_CONFIGURED"}
    lookup = {item["id"]: item for item in evidence}
    try:
        raw = provider.daily_commentary({"evidence": evidence}, EvidenceSelection.model_json_schema())
        chosen = EvidenceSelection.model_validate(raw).model_dump()
        for group, ids in chosen.items():
            if len(ids) != len(set(ids)) or any(
                key not in lookup or (group != "summary" and group != lookup[key]["section"]) for key in ids
            ):
                raise ValueError("AI_EVIDENCE_REFERENCE_INVALID")
        return {"status": "AVAILABLE", "model": provider.model, "sections": {
            group: [{"evidence_id": key, "text": lookup[key]["text"]} for key in ids]
            for group, ids in chosen.items()
        }}
    except GroqError as exc:
        return {"status": "AI_UNAVAILABLE", "reason": str(exc)}
    except (ValidationError, ValueError, TypeError, KeyError, RuntimeError):
        return {"status": "AI_INVALID_OUTPUT", "reason": "AI_EVIDENCE_VALIDATION_FAILED"}


def verified_commentary(ai, evidence):
    if (not isinstance(ai, dict) or set(ai) != {"status", "model", "sections"}
            or ai.get("status") != "AVAILABLE" or not isinstance(ai.get("model"), str)
            or not 0 < len(ai["model"]) <= 120):
        return False
    lookup = {item["id"]: item for item in evidence}
    try:
        sections = ai["sections"]
        ids = {section: [line["evidence_id"] for line in lines] for section, lines in sections.items()}
        EvidenceSelection.model_validate(ids)
        return all(len(ids[section]) == len(set(ids[section])) and all(
            set(line) == {"evidence_id", "text"} and lookup[line["evidence_id"]]["text"] == line["text"]
            and (section == "summary" or lookup[line["evidence_id"]]["section"] == section) for line in lines)
            for section, lines in sections.items())
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def describe(entry, forecast):
    evidence = []
    def add(key, section, statement):
        evidence.append({"id": key, "section": section, "text": statement})

    for side, profile in zip(("home", "away"), entry["analysis"]["report"]["teams"], strict=True):
        team = profile["team"]
        group = f"{side}_advantages"
        for size, form in profile["windows"].items():
            matches = form["matches"]
            if form["status"] == "AVAILABLE":
                add(f"{side}_form_{size}", "evidence",
                    f"{team} son {size} maçta {form['wins']} galibiyet ve {form['draws']} beraberlik aldı.")
                if size == "5":
                    add(f"{side}_goals", "goals",
                        f"{team} son 5 maçta maç başına {form['goals_for']} gol attı ve {form['goals_against']} gol yedi.")
            else:
                add(f"{side}_form_{size}", "warnings", f"{team} için son {size} maç penceresinde {matches} uygun maç var.")
        venue = profile[side]
        if venue["status"] == "AVAILABLE":
            location = "iç sahada" if side == "home" else "deplasmanda"
            add(f"{side}_venue", group, f"{team} {location} {venue['matches']} maçta ortalama "
                f"{venue['points_per_match']} puan aldı.")
        for name, label in (("corners_for", "korner"), ("yellow_cards", "sarı kart"), ("red_cards", "kırmızı kart")):
            value = profile.get("technical", {}).get("metrics", {}).get(name)
            if value is not None:
                add(f"{side}_{name}", "evidence", f"{team} için {value['matches']} maçta "
                    f"ortalama {value['average']} {label} kaydedildi.")
    if forecast["status"] != "CALIBRATED":
        add("model_coverage", "risks", "Bu maç için kalibrasyon ve örneklem kapılarını geçen bir olasılık bulunamadı.")
    add("archive_scope", "risks", "Skorlar arşiv sağlayıcısının kaynak bildirimleridir.")
    return evidence


def archive_stamp(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return value if model.ordered_time(value) else None


def fixture_kickoff(fixture, now):
    kickoff = archive_stamp(fixture.get("kickoff_utc"))
    observed = archive_stamp(fixture["archive_receipt"]["observed_at"])
    if (kickoff and observed and observed <= now and observed < kickoff
            and kickoff.astimezone(ISTANBUL).date().isoformat() == fixture["date"]):
        return kickoff
    return None


def day_prefix(day):
    return f"daily-predictions/date={day}/"


def prediction_key(day, match_id, model_version, input_sha256):
    return f"{day_prefix(day)}match={digest(match_id.encode())}/model={model_version}/input={input_sha256}.json"


def read_record(store, key, expected_sha256=None, *, info=None, packed_read=False, now=None, evidence_store=None):
    if packed_read:
        body, head = store.get_object_with_info(key, MAX_RECORD_BYTES)
        if info is not None and not same_list_receipt(info, head):
            raise ValueError("PREDICTION_LIST_RECEIPT_CHANGED")
    else:
        head = info if info is not None else store.head_object(key)
        if head is None:
            return None
    checksum = (head.metadata or {}).get("sha256", "")
    if (not HEX_SHA.fullmatch(checksum) or (expected_sha256 is not None and checksum != expected_sha256)
            or not 0 < head.size <= MAX_RECORD_BYTES):
        raise ValueError("PREDICTION_RECEIPT_INVALID")
    if not packed_read:
        body = store.get_object_bounded(key, head.size)
    if len(body) != head.size or digest(body) != checksum:
        raise ValueError("PREDICTION_READBACK_FAILED")
    row = json.loads(body)
    if row.get("prematch_evidence"):
        from app.analysis import prematch_evidence as evidence

        now = now or datetime.now(ISTANBUL)
        link = row["prematch_evidence"]
        snapshot, receipt = evidence.read_snapshot(evidence_store if evidence_store is not None else store,
                                                    link["key"], now, expected_sha=link["sha256"])
        expected = evidence.projection(snapshot, receipt)
        if verified_commentary(row.get("ai"), expected["evidence"]):
            expected["ai"] = row["ai"]
        if (key != prediction_key(row["day"], row["match_id"], row["model_version"], row["input_sha256"])
                or canonical(row) != canonical(expected)):
            raise ValueError("PREMATCH_PREDICTION_READBACK_INVALID")
        exact = info.last_modified if packed_read and info is not None else None
        archived = evidence.stamp(exact if exact and exact.microsecond else evidence.observed_at(head))
        if not evidence.stamp(row["created_at"]) <= archived <= now or archived >= evidence.stamp(row["kickoff"]):
            raise ValueError("PREMATCH_PREDICTION_STORAGE_TIME_UNVERIFIED")
        return row, checksum
    if (key != prediction_key(row["day"], row["match_id"], row["model_version"], row["input_sha256"])
            or not HEX_SHA.fullmatch(row["input_sha256"]) or row["source"]["licence"] != "CC0-1.0"
            or row["publication_status"] != "UNPUBLISHED"):
        raise ValueError("PREDICTION_IDENTITY_INVALID")
    source = row["source"]
    if not any((source["revision"], source["source_url"], source["licence"], source["licence_url"])
               == (pin.revision, pin.url, pin.licence, pin.licence_url)
               for pin in source_versions(row["league"], row["season"])):
        raise ValueError("PREDICTION_SOURCE_NOT_APPROVED")
    probabilities = row["forecast"]["probabilities"]
    if any(not row["forecast"]["calibration"]["markets"][market]["passed"]
           or not model.valid_market(market, values) for market, values in probabilities.items()):
        raise ValueError("PREDICTION_CALIBRATION_INVALID")
    return row, checksum


def prepare(output, source, entry, fixture, history, now, provider, metrics, calibration, clock, ai_pause):
    day, match_id = entry["day"], fixture["id"]
    cutoff = cutoff_at(date.fromisoformat(day))
    used = model.known_before(history, fixture, cutoff, require_evidence=True)
    archive_input = entry["evidence"]["verified_archive_sha256"]
    identity = {"fixture": entry["evidence"]["fixture"], "archive": archive_input, "cutoff": cutoff.isoformat(),
                "training": [(row["id"], row["archive_receipt"]["parquet_sha256"]) for row in used],
                "calibration_protocol": CALIBRATION_PROTOCOL}
    input_hash = digest(canonical(identity))
    key = prediction_key(day, match_id, model.VERSION, input_hash)
    existing = read_record(output, key) or read_record(source, key)
    if existing is not None:
        metrics["cached_records"] += 1
        return existing[0]
    analysis_receipt = save_snapshot(output, entry, authorized=True)
    read_daily_snapshot(output, analysis_receipt["key"], analysis_receipt["sha256"])
    forecast = model.statistical_only(history, fixture, cutoff, calibration=calibration)
    kickoff = fixture_kickoff(fixture, now)
    evidence = describe(entry, forecast)
    analysis = entry["analysis"]["report"]
    ai = {"status": "AI_UNAVAILABLE", "reason": "INSUFFICIENT_DATA"}
    if min(team["coverage"]["eligible"] for team in analysis["teams"]) >= 5:
        if ai_pause:
            ai = {"status": "AI_UNAVAILABLE", "reason": ai_pause}
        elif provider is not None and metrics["ai_requests"] >= MAX_AI_CALLS:
            ai = {"status": "AI_UNAVAILABLE", "reason": "REQUEST_BUDGET"}
        else:
            metrics["ai_requests"] += int(provider is not None)
            ai = commentary(provider, evidence)
    generated = clock()
    record = {
        "match_id": match_id, "league": fixture["league"], "season": fixture["season"], "day": day,
        "home_team": fixture["home_team"], "away_team": fixture["away_team"],
        "home_team_id": fixture["home_team_id"], "away_team_id": fixture["away_team_id"],
        "kickoff": kickoff.isoformat() if kickoff else None,
        "historical": bool((kickoff and kickoff <= generated) or day < generated.astimezone(ISTANBUL).date().isoformat()),
        "source": entry["evidence"]["fixture"], "analysis_snapshot_key": snapshot_key(entry),
        "model_version": model.VERSION, "input_sha256": input_hash, "created_at": generated.isoformat(),
        "cutoff": cutoff.isoformat(), "training_ids": [row["id"] for row in used], "forecast": forecast,
        "statistics": analysis["teams"], "evidence": evidence, "ai": ai,
        "publication_status": "UNPUBLISHED", "published_at": None, "publication_receipt": None,
    }
    body = canonical(record)
    if len(body) > MAX_RECORD_BYTES:
        raise ValueError("PREDICTION_RECORD_TOO_LARGE")
    receipt = archive_verified(output, key, body, "application/json")
    stored, _ = read_record(output, key, receipt["sha256"])
    return stored


def run(day, source, *, now=None, provider=None, output=None, technical_session=None,
        max_matches=MAX_MATCHES, max_reads=MAX_READS):
    clock = (lambda: datetime.now(ISTANBUL)) if now is None else (lambda: now)
    now = clock()
    season = _season(day)
    if (not model.ordered_time(now) or season not in SEASONS or day > now.astimezone(ISTANBUL).date()
            or not 1 <= max_matches <= MAX_MATCHES or not 1 <= max_reads <= MAX_READS):
        raise ValueError("INVALID_PREDICTION_SCOPE")
    if isinstance(source, R2ObjectStore) and source.bucket != BUCKET:
        raise ValueError("ARCHIVE_BUCKET_MISMATCH")
    output = InMemoryObjectStore() if output is None else output
    if type(output) is not InMemoryObjectStore:
        raise PermissionError("PREDICTION_DRY_RUN_REQUIRES_IN_MEMORY_OUTPUT")
    if technical_session is not None and technical_session.scalar(text("SHOW transaction_read_only")) != "on":
        raise PermissionError("TECHNICAL_SOURCE_REQUIRES_READ_ONLY_TRANSACTION")
    reads = ArchiveReads(source, max_reads)
    metrics = Counter(dict.fromkeys(("examined", "eligible", "statistical_analyses", "calibrated",
                                     "ai_comments", "cached_records", "ai_requests"), 0))
    skipped, failures, blocked, records = Counter(), [], [], []
    ai_pause = None
    for league in LEAGUES:
        if reason := source_block(league, season):
            blocked.append({"league": league, "reason": reason})
            continue
        try:
            fixtures = read_day(reads, league, season, day, with_receipt=True)
            metrics["examined"] += len(fixtures)
            pairs = {(team_key(row["home_team"]), team_key(row["away_team"])) for row in fixtures}
            if len(pairs) != len(fixtures):
                skipped["AMBIGUOUS_FIXTURES"] += len(fixtures)
                continue
            eligible = [row for row in fixtures if row["regulation"] is None]
            skipped["SOURCE_SCORE_ALREADY_REPORTED"] += len(fixtures) - len(eligible)
            remaining = max_matches - metrics["eligible"]
            skipped["MATCH_LIMIT"] += max(0, len(eligible) - remaining)
            if not eligible or not remaining:
                continue
            history = deduplicate(read_season(reads, source_for(league, season),
                with_observation=True, with_receipt=True, before=day))
            cutoff = cutoff_at(day)
            training = [row for row in history if row["regulation"] is not None
                        and row["observed_at"] is not None and row["observed_at"] < cutoff]
            calibration = model.calibrate(training)
            for fixture in sorted(eligible, key=lambda row: row["id"])[:remaining]:
                proof_time = archive_stamp(fixture["archive_receipt"]["observed_at"])
                if proof_time is None or proof_time > now:
                    skipped["FIXTURE_OBSERVATION_UNVERIFIED"] += 1
                    continue
                metrics["eligible"] += 1
                try:
                    entry = build_analysis_entry(fixture, day, history, technical_session)
                    ai_calls = metrics["ai_requests"]
                    record = prepare(output, reads, entry, fixture, history, now, provider, metrics, calibration, clock, ai_pause)
                    if metrics["ai_requests"] > ai_calls and record["ai"].get("reason") in {
                        "HTTP_401", "HTTP_403", "HTTP_429", "MODEL_NOT_FOUND",
                    }:
                        ai_pause = record["ai"]["reason"]
                except (ValueError, RuntimeError, PermissionError, KeyError):
                    skipped["RECORD_VERIFICATION_FAILED"] += 1
                    continue
                metrics["statistical_analyses"] += 1
                metrics["calibrated"] += record["forecast"]["status"] == "CALIBRATED"
                metrics["ai_comments"] += record["ai"]["status"] == "AVAILABLE"
                if record["forecast"]["status"] in {"INSUFFICIENT_DATA", "MODEL_NOT_CALIBRATED"}:
                    skipped[record["forecast"]["status"]] += 1
                records.append(record)
        except Exception:
            failures.append({"league": league, "reason": "SOURCE_ARCHIVE_UNAVAILABLE"})
    return {"day": day.isoformat(), "mode": "DRY_RUN", "model": model.VERSION,
            "metrics": {**metrics, "r2_requests": reads.calls.total()}, "skipped": dict(skipped),
            "ai_pause_reason": ai_pause,
            "blocked_leagues": blocked, "source_failures": failures, "records": records,
            "objects": [{"key": obj.key, "sha256": obj.metadata["sha256"]} for obj in output.list_objects()]}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", required=True)
    parser.add_argument("--day", type=date.fromisoformat, default=datetime.now(ISTANBUL).date())
    parser.add_argument("--max-matches", type=int, default=MAX_MATCHES)
    parser.add_argument("--prematch", action="store_true")
    parser.add_argument("--settle", action="store_true", help="Join earlier prematch evidence to verified final scores.")
    parser.add_argument("--league", choices=("all", *LEAGUES), default="all")
    parser.add_argument("--max-r2-reads", type=int)
    parser.add_argument("--max-groq-calls", type=int, default=0)
    parser.add_argument("--repeat", action="store_true", help="Repeat the prematch dry-run in the same in-memory store.")
    parser.add_argument("--with-groq", action="store_true", help="Explicit opt-in to at most five inference requests.")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if (args.prematch and (args.with_groq or args.max_groq_calls != 0)
            or not args.prematch and (args.settle or args.repeat or args.league != "all" or args.max_groq_calls)):
        parser.error("Prematch uses zero Groq calls. Settlement, league and repeat apply only to prematch.")
    cfg = Settings(_env_file=None, **{
        name: os.getenv(f"DAILY_ANALYSIS_READ_{name.upper()}") or None
        for name in ("r2_endpoint", "r2_bucket", "r2_access_key_id", "r2_secret_access_key")
    })
    report = {"day": args.day.isoformat(), "mode": "DRY_RUN", "status": "NOT_RUN",
              "reason": "READ_ONLY_R2_CREDENTIALS_REQUIRED"}
    if cfg.r2_configured:
        technical_url = None if args.prematch else os.getenv("DAILY_ANALYSIS_READ_DATABASE_URL")
        technical = Settings(_env_file=None, database_url=technical_url)
        store = R2ObjectStore(settings=cfg, client_config=Config(connect_timeout=3, read_timeout=5,
                                                                retries={"total_max_attempts": 1}))
        provider = create_ai_provider(timeout_seconds=8) if args.with_groq else None
        try:
            if args.prematch:
                from app.jobs.prematch_dry_run import run as run_prematch

                output = InMemoryObjectStore()
                options = {"output": output, "league": args.league, "max_matches": args.max_matches,
                           "max_reads": 1000 if args.max_r2_reads is None else args.max_r2_reads, "max_groq_calls": 0, "settle": args.settle}
                report = run_prematch(args.day, store, **options)
                if args.repeat:
                    report["repeat_metrics"] = run_prematch(args.day, store, **options)["metrics"]
            else:
                context = storage_session(technical, readonly=True) if technical_url else nullcontext()
                with context as sql:
                    report = run(args.day, store, provider=provider, max_matches=args.max_matches,
                                 max_reads=MAX_READS if args.max_r2_reads is None else args.max_r2_reads,
                                 technical_session=sql)
        except Exception:
            report.update(status="BLOCKED", reason="DRY_RUN_SOURCE_OR_CONFIGURATION_FAILED")
        finally:
            store.client.close()
            if provider:
                provider.close()
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.report:
        args.report.write_text(rendered + "\n", encoding="utf8")
    print(rendered)
    return int(report.get("status") not in (None, "CHECKED") or bool(report.get("source_failures")))


if __name__ == "__main__":
    raise SystemExit(main())
