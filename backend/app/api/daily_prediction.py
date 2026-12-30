"""V3 daily comparisons, experimental probabilities and evidence-gated evaluation."""
from contextlib import contextmanager
from os import getenv
from threading import Lock
from datetime import date, datetime, timedelta
import logging
from time import monotonic
from typing import Annotated, Literal

from botocore.config import Config
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text

from app.analysis import advanced_match_analysis as descriptive
from app.analysis import daily_prediction as model
from app.analysis.daily_preview import cached_history_for_day, prepare_previews
from app.analysis.prediction_publication import LEDGER, RECORD_COLUMNS, publication_matches
from app.api.analysis_technical import attach_team_metrics
from app.api.cup_analysis import CUP_IDS, cup_analysis
from app.api.cup_archive_analysis import cup_archive_analysis
from app.api.match_center import read_db
from app.api.daily_fixtures import collect_fixtures, fixture_pair, with_active_fixtures
from app.api.r2_daily_bulletin import _season, read_day
from app.analysis.r2_match_analysis import ISTANBUL, LEAGUES, cutoff_at, team_key
from app.analysis.verified_read_cache import VerifiedReadCache
from app.api.r2_match_analysis import READ_METRICS, load, measured_store
from app.core.config import get_settings
from app.jobs.daily_analysis_snapshot import DAILY_MODEL, lookup_daily_snapshot
from app.jobs.daily_analysis_worker import ArchiveReads
from app.jobs.daily_prediction_worker import SOURCE_NAMES, archive_stamp, day_prefix, prediction_key, read_record
from app.jobs.european_league_r2 import BUCKET, SEASONS, source_block, source_versions
from app.storage.r2 import R2ObjectStore
from app.storage.r2_daily import latest_snapshot, instant

router = APIRouter(prefix="/analysis/v3", tags=["Daily match analysis V3"])
Team = Annotated[str, Query(min_length=1, max_length=150)]
_READY = VerifiedReadCache(ttl_seconds=30, max_entries=64)
_DAILY_FEED = VerifiedReadCache(ttl_seconds=30, max_entries=2)
_FIXTURES = VerifiedReadCache(ttl_seconds=30, max_entries=12)
_FEED_LOCK = Lock()
_FIXTURE_LOCK = Lock()
fixture_router = APIRouter(prefix="/fixtures", tags=["Verified daily fixtures"])
feed_router = APIRouter(prefix="/predictions", tags=["Daily prediction feed"])
LOGGER = logging.getLogger("uvicorn.error")


class SnapshotMissing(Exception):
    pass


def scope(league: str, season: str):
    if league in CUP_IDS and season == "2026-2027":
        return league, season
    if league not in LEAGUES or season not in SEASONS:
        raise HTTPException(422, detail="UNSUPPORTED_ARCHIVE_SCOPE")
    if blocked := source_block(league, season):
        raise HTTPException(422, detail=blocked)
    return league, season


def validated_match(
    scope_key: Annotated[tuple[str, str], Depends(scope)],
    day: date,
    home_team: Team,
    away_team: Team,
    match_id: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
):
    league, season = scope_key
    if not date(int(season[:4]), 7, 1) <= day < date(int(season[-4:]), 7, 1):
        raise HTTPException(422, detail="MATCH_OUTSIDE_SEASON")
    home, away = team_key(home_team), team_key(away_team)
    if not home or not away or home == away:
        raise HTTPException(422, detail="INVALID_COMPARISON_SCOPE")
    return league, season, day, home, away, match_id


ValidatedMatch = Annotated[tuple, Depends(validated_match)]


def resolved_fixture(selection, now):
    league, _, day, home, away, match_id = selection
    report = nearby_fixtures(day, now)
    selected = [row for row in report["matches"] if row["league_id"] == league
                and (row["id"] == match_id.removeprefix("fixture:") or (
                    row["source"] == "OpenLigaDB" and "fixture:openligadb:" + row["source_match_id"] == match_id))
                and fixture_pair(row, league) == fixture_pair({"home_team": home, "away_team": away}, league)]
    if len(selected) != 1:
        raise HTTPException(404, detail="VERIFIED_FIXTURE_NOT_FOUND")
    return selected[0]


def match_scope(selection: ValidatedMatch):
    league, season, day, home, away, match_id = selection
    if league in CUP_IDS:
        raise HTTPException(422, detail="UNSUPPORTED_ARCHIVE_SCOPE")
    if match_id and match_id.startswith("fixture:"):
        return fixture_history(resolved_fixture(selection, datetime.now(ISTANBUL)), league, season, day)
    rows = load(league, season)
    matches = [row for row in rows if row["date"] == day.isoformat()
               and (match_id is None or row["id"] == match_id)
               and team_key(row["home_team"]) == home and team_key(row["away_team"]) == away]
    if len(matches) != 1:
        raise HTTPException(404, detail="VERIFIED_FIXTURE_NOT_FOUND")
    return league, season, rows, matches[0]


def fixture_history(fixture, league, season, day):
    store = open_read_store()
    try:
        rows = cached_history_for_day(
            store, league, season, day, target_teams=(fixture["home_team"], fixture["away_team"])
        )
    except Exception as exc:
        LOGGER.warning("daily_fixture_history_failed league=%s season=%s error_type=%s", league, season, type(exc).__name__)
        raise HTTPException(503, detail="VERIFIED_ARCHIVE_UNAVAILABLE") from exc
    finally:
        store.client.close()
    return league, season, rows, {**fixture, "regulation": fixture["score"],
        "observed_at": archive_stamp(fixture["source_observed_at"])}


MatchScope = Annotated[tuple, Depends(match_scope)]


def context(league, season, match, cutoff, *, history=()):
    observations = [row["observed_at"] for row in history if row["observed_at"] is not None]
    return {
        "league": league, "season": season,
        "match": {**{key: match[key] for key in ("id", "date", "home_team", "away_team")},
                  "kickoff_time": match.get("kickoff_time"),
                  "kickoff_status": "SOURCE_VERIFIED" if match.get("kickoff_time") else "UNKNOWN"},
        "model_version": model.VERSION, "observation_cutoff": cutoff.isoformat(),
        "source_evidence": {
            "archive": "VERIFIED_R2_SOURCE_REPORTED",
            "fixture_source_url": match.get("source_url"),
            "fixture_observed_at": match["observed_at"].isoformat() if match["observed_at"] else None,
            "latest_input_observation": max(observations).isoformat() if observations else None,
            "input_source_urls": sorted({row["source_url"] for row in history if row.get("source_url")}),
        },
    }


def ready_analysis(selection, metrics):
    def read():
        metrics["snapshot_cache"] = "MISS"
        store = R2ObjectStore(client_config=Config(
            connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 1}))
        try:
            if store.bucket != BUCKET:
                raise ValueError("ARCHIVE_BUCKET_MISMATCH")
            report = lookup_daily_snapshot(measured_store(store), *selection)
            if report is None:
                raise SnapshotMissing
            return report
        finally:
            store.client.close()

    try:
        if get_settings().app_env.strip().lower() == "production":
            metrics["snapshot_cache"] = "HIT"
            return _READY.get((BUCKET, *selection), read)
        return read()
    except SnapshotMissing:
        return None
    except Exception:
        metrics["snapshot_cache"] = "UNAVAILABLE"
        return None


def archived_commentary(report, now):
    match = report["match"]
    prefix = prediction_key(match["date"], match["id"], model.VERSION, "").removesuffix("input=.json")
    try:
        store = open_read_store()
        try:
            archive = ArchiveReads(store, limit=25, deadline=monotonic() + 3)
            candidates = archive.list_objects_bounded(prefix, 12)
            verified = []
            for obj in candidates:
                record, _ = read_record(archive, obj.key)
                if (record["league"], record["season"], record["match_id"], record["day"], record["cutoff"]) != (
                    report["league"], report["season"], match["id"], match["date"], report["cutoff"]
                ) or archive_stamp(record["created_at"]) > now:
                    continue
                if any(team_key(record[key]) != team_key(match[key]) for key in ("home_team", "away_team")):
                    continue
                ai = record["ai"]
                if ai["status"] != "AVAILABLE":
                    continue
                evidence = {fact["id"]: fact for fact in record["evidence"]}
                claims = ai["sections"]
                if not all(
                    claim["evidence_id"] in evidence and claim["text"] == evidence[claim["evidence_id"]]["text"]
                    and (section == "summary" or evidence[claim["evidence_id"]]["section"] == section)
                    for section, items in claims.items() for claim in items
                ):
                    continue
                verified.append((archive_stamp(record["created_at"]), obj.key, ai))
            if verified:
                return max(verified, key=lambda record: record[:2])[2]
        finally:
            store.client.close()
    except Exception:
        return None
    return None


@router.get("/daily-match")
def daily_match(selection: ValidatedMatch, include_technical: bool = False, include_commentary: bool = False,
                scope: Literal["all", "domestic", "european"] | None = None, last: int = 10):
    league, season, day, _, _, match_id = selection
    now = datetime.now(ISTANBUL)
    if league in CUP_IDS:
        if scope is not None:
            return cup_archive_analysis(selection, now, scope, last)
        return cup_analysis(selection, now)
    started = monotonic()
    metrics = {"snapshot_cache": "SKIPPED", "season_cache": "SKIPPED", "r2_reads": 0,
               "delivery": "UNAVAILABLE", "compute_ms": 0.0}
    token = READ_METRICS.set(metrics)
    try:
        fixture = resolved_fixture(selection, now) if match_id and match_id.startswith("fixture:") else None
        report = None
        if day <= now.date():
            if fixture is None:
                report = ready_analysis(selection, metrics)
            elif fixture["archive_day"] == day.isoformat():
                report = ready_analysis((league, season, day, fixture["home_team"], fixture["away_team"],
                                         fixture["id"]), metrics)
                if report is not None:
                    kickoff = fixture["kickoff_time"]
                    report = {**report, "match": {**report["match"], "kickoff_time": kickoff,
                              "kickoff_status": "SOURCE_VERIFIED" if kickoff else "UNKNOWN"}}
        if report is None:
            _, _, rows, match = (fixture_history(fixture, league, season, day) if fixture is not None
                                 else match_scope(selection))
            cutoff = min(now, cutoff_at(day))
            history = [row for row in rows if row["date"] < day.isoformat()]
            used = model.known_before(history, match, cutoff, require_evidence=True)
            compute_started = monotonic()
            calculated = descriptive.compare(history, match["home_team"], match["away_team"], cutoff, True, 10)
            metrics["compute_ms"] = round((monotonic() - compute_started) * 1000, 2)
            report = {**context(league, season, match, cutoff, history=used), **calculated,
                      "model_version": DAILY_MODEL, "analysis_delivery": "COMPUTED",
                      "generated_at": datetime.now(ISTANBUL).isoformat(),
                      "cutoff": cutoff.isoformat(), "mode": "historical", "sample_size": len(used),
                      "limitations": ["SOURCE_REPORTED_SCORES"] + (
                          [] if match.get("kickoff_time") else ["KICKOFF_UNKNOWN"]) }
            urls = set(report["source_evidence"]["input_source_urls"])
            pins = source_versions(league, season)
            report["source_evidence"]["input_revisions"] = sorted({pin.revision for pin in pins if pin.url in urls})
            report["source_evidence"]["fixture_revision"] = next(
                (pin.revision for pin in pins if pin.url == match.get("source_url")), None)
        if include_technical:
            if report["analysis_delivery"] == "SNAPSHOT":
                def load_technical_history():
                    return (fixture_history(fixture, league, season, day) if fixture is not None
                            else match_scope(selection))[2]
                attach_team_metrics(report["teams"], league, season, min(now, cutoff_at(day)),
                                    preserve_archived=True, load_history=load_technical_history)
            else:
                attach_team_metrics(report["teams"], league, season, min(now, cutoff_at(day)), history=history)
        metrics["delivery"] = report["analysis_delivery"]
        if include_commentary and day <= now.date():
            report = {**report, "ai_commentary": archived_commentary(report, now)}
        return report
    finally:
        READ_METRICS.reset(token)
        LOGGER.info("daily_analysis snapshot_cache=%s season_cache=%s r2_reads=%d delivery=%s compute_ms=%.2f duration_ms=%.2f",
                    metrics["snapshot_cache"], metrics["season_cache"], metrics["r2_reads"], metrics["delivery"],
                    metrics["compute_ms"], (monotonic() - started) * 1000)


@router.get("/probabilities")
def probabilities(selected: MatchScope, mode: Literal["current", "historical"] = "current"):
    league, season, rows, match = selected
    now = datetime.now(ISTANBUL)
    day = date.fromisoformat(match["date"])
    cutoff = min(now, cutoff_at(day))
    report = {**context(league, season, match, cutoff), "model_parameters": model.PARAMETERS,
              "mode": mode, "publication_status": "UNPUBLISHED", "probability_unit": "PERCENT",
              "sample_size": None, "limitations": ["KICKOFF_UNKNOWN", "SELECTED_SEASON_ONLY"]}
    # Date-only records cannot prove kickoff. A future-date preview is explicitly unpublished.
    kickoff = archive_stamp(match.get("kickoff_time"))
    is_prematch = kickoff > now if kickoff else day > now.date()
    if mode == "historical" or not is_prematch or match["regulation"] is not None:
        return {**report, "status": "INSUFFICIENT_TEMPORAL_EVIDENCE"}
    history = model.known_before(rows, match, cutoff, require_evidence=True)
    stats = model.statistical_only(history, match, cutoff)
    report.update(context(league, season, match, cutoff, history=history),
                  sample_size=stats["coverage"], analysis_mode=stats["mode"])
    if stats["status"] == "INSUFFICIENT_DATA":
        relaxed, relaxed_means = model.fit(model.known_before(rows, match, cutoff, require_evidence=False), match)
        return {**report, "status": "INSUFFICIENT_TEMPORAL_EVIDENCE" if relaxed_means else "INSUFFICIENT_DATA",
                "candidate_sample_size": relaxed}
    result = {**report, "status": stats["status"]}
    if stats["probabilities"]:
        result["probabilities"] = model.percent_markets(stats["probabilities"])
    return result


def publication_rows(day):
    if getenv("MA_ANALIZ_STORAGE_MODE") == "r2_only":
        # A source snapshot is not a certified pre-match publication receipt.
        return {}
    try:
        with contextmanager(read_db)() as session:
            if not session.scalar(text(f"SELECT to_regclass('public.{LEDGER}') IS NOT NULL")):
                return {}
            rows = session.execute(text(f"""
                SELECT {RECORD_COLUMNS}, CASE WHEN current_setting('track_commit_timestamp') = 'on'
                    THEN pg_xact_commit_timestamp(xmin) END AS committed_at FROM public.{LEDGER}
                WHERE publication_status = 'PUBLISHED'
                  AND kickoff >= :start AND kickoff < :finish LIMIT 101
            """), {"start": cutoff_at(day), "finish": cutoff_at(day + timedelta(days=1))}).mappings().all()
            if len(rows) > 100:
                raise ValueError("PUBLICATION_READ_LIMIT")
            return {row["publication_receipt"]: row for row in rows}
    except Exception:
        LOGGER.info("daily_prediction_publication_ledger_unavailable")
        return {}


def card(record, *, publication=None, preview=False):
    forecasts = record["forecast"]
    kickoff = archive_stamp(record["kickoff"])
    created = archive_stamp(record["created_at"])
    usable = kickoff is not None and created is not None and created < kickoff
    markets = {market: {"selection": max(values, key=values.get),
                        "probability": max(values.values())}
               for market, values in forecasts["probabilities"].items()} if usable else {}
    status = "KICKOFF_UNVERIFIED" if forecasts["status"] == "CALIBRATED" and not usable else forecasts["status"]
    return {**{name: record[name] for name in ("match_id", "day", "league", "season", "home_team", "away_team",
                                               "kickoff", "model_version", "created_at")},
            "league_name": SOURCE_NAMES[record["league"]], "status": status,
            "risk": "LIMITED_DATA" if forecasts["status"] != "CALIBRATED" else "MODEL_UNCERTAINTY",
            "coverage": forecasts["coverage"], "markets": markets,
            "ai": record["ai"], "source_revision": record["source"]["revision"],
            "fixture_source": record["source"].get("fixture", "OpenFootball"),
            "fixture_licence": record["source"].get("licence"),
            "history_source": "R2 / OpenFootball", "delivery": "PREVIEW" if preview else "ARCHIVED",
            "input_sha256": record.get("input_sha256"), "observation_cutoff": record.get("cutoff"),
            "fixture_observed_at": record["source"].get("observed_at"),
            "publication_status": "PUBLISHED" if publication else "UNPUBLISHED",
            "published_at": publication["published_at"] if publication else None,
            "publication_receipt": publication["publication_receipt"] if publication else None}


def build_feed(store, day, now, receipts, *, ai_configured, preview_loader=None):
    reads = ArchiveReads(store, limit=330)
    status = "NO_ELIGIBLE_FIXTURES"
    responses, failed = [], 0
    fixture_count = 0
    season = _season(day)
    if season not in SEASONS:
        return {"day": day.isoformat(), "status": "SOURCE_UNAVAILABLE", "ai_configured": ai_configured,
                "published": [], "statistical": [], "metrics": {"r2_requests": 0}}
    items = reads.list_objects_bounded(day_prefix(day), 100)
    if callable(receipts):
        receipts = receipts() if items else {}
    published_by_key = {receipt["source_evidence"].get("prediction_key"): receipt
                        for receipt in receipts.values() if isinstance(receipt.get("source_evidence"), dict)}
    for item in items:
        try:
            row, checksum = read_record(reads, item.key)
            if (row["day"] != day.isoformat() or row["league"] not in LEAGUES
                    or row["season"] != season or source_block(row["league"], season)
                    or archive_stamp(row["created_at"]) > now):
                raise ValueError("DAILY_PREDICTION_SCOPE_INVALID")
            receipt = published_by_key.get(item.key)
            published = receipt if receipt and publication_matches(
                receipt, item.key, checksum, row, now, archived_at=item.last_modified, require_commit=True,
            ) else None
            responses.append(card(row, publication=published))
        except (ValueError, RuntimeError, TypeError, KeyError, AttributeError):
            failed += 1
    fixtures = preview_loader(reads, day, now) if preview_loader is not None else None
    if fixtures:
        displaced = set(fixtures.get("displaced_archive_ids", ()))
        current = {row["id"]: row for row in fixtures["matches"] if row["kickoff_time"]}
        responses = [response for response in responses if response["match_id"] not in displaced]
        for response in responses:
            fixture = current.get(response["match_id"])
            if fixture is None or response["publication_status"] == "PUBLISHED":
                continue
            response.update(kickoff=fixture["kickoff_time"], fixture_source=fixture["source"],
                            fixture_licence=fixture["licence"], fixture_resolved=True)
            if response["markets"] and archive_stamp(response["created_at"]) >= archive_stamp(fixture["kickoff_time"]):
                response.update(markets={}, status="KICKOFF_UNVERIFIED")
    if responses:
        status = "AVAILABLE"
    elif fixtures is not None:
        prepared_at = fixtures.get("as_of", now)
        preview = prepare_previews(store, fixtures, prepared_at)
        fixture_count = preview["metrics"]["candidate_matches"]
        failed += len(fixtures["failures"])
        if preview["records"]:
            status = "AVAILABLE"
        elif preview["pending"]:
            status = "HISTORY_UNAVAILABLE"
        elif failed:
            status = "SOURCE_UNAVAILABLE"
        return {"day": day.isoformat(), "status": status, "ai_configured": ai_configured,
                "published": [], "statistical": [card(row, preview=True) for row in preview["records"][:12]],
                "pending": preview["pending"][:12], "fixture_failures": fixtures["failures"],
                "metrics": {"r2_requests": reads.calls.total() + preview["metrics"]["r2_history_requests"],
                            "unavailable": failed, "fixtures_pending": fixture_count, **preview["metrics"]}}
    else:
        for league in LEAGUES:
            if source_block(league, season):
                continue
            try:
                fixtures = read_day(reads, league, season, day)
                fixture_count += sum(fixture["regulation"] is None for fixture in fixtures)
            except Exception:
                failed += 1
        status = ("SOURCE_UNAVAILABLE" if failed else
                  "AWAITING_ANALYSIS" if fixture_count else "NO_ELIGIBLE_FIXTURES")
    ordered = sorted(responses, key=lambda row: (row["created_at"], row["match_id"]), reverse=True)
    published = {}
    statistical = {}
    for row in ordered:
        (published if row["publication_status"] == "PUBLISHED" else statistical).setdefault(row["match_id"], row)
    return {"day": day.isoformat(), "status": status, "ai_configured": ai_configured,
            "published": list(published.values())[:12],
            "statistical": [row for key, row in statistical.items() if key not in published][:12],
            "metrics": {"r2_requests": reads.calls.total(), "unavailable": failed, "fixtures_pending": fixture_count}}


def open_read_store():
    try:
        store = R2ObjectStore(settings=get_settings(), client_config=Config(connect_timeout=2, read_timeout=3,
                                                  retries={"total_max_attempts": 1}))
        if store.bucket != BUCKET:
            store.client.close()
            raise ValueError("ARCHIVE_BUCKET_MISMATCH")
        return store
    except Exception as exc:
        raise HTTPException(503, detail="R2_ARCHIVE_UNAVAILABLE") from exc


def stored_fixtures(store, day, now):
    """Read verified snapshot bytes; keep source evidence and freshness separate."""
    snapshot = latest_snapshot(store, day, now=now)
    if snapshot is None:
        return None
    season = _season(day)
    rows = snapshot["matches"]
    if any(row["season"] != season or row["league_id"] not in LEAGUES
           or source_block(row["league_id"], season) for row in rows):
        raise ValueError("BULLETIN_SOURCE_SCOPE_BLOCKED")
    # Re-observe current/upcoming fixtures when the saved view is stale.
    if now - instant(snapshot["observed_at"]) > timedelta(minutes=15):
        return None
    return {**snapshot, "season": season, "partition_matches": None,
            "linked_archive_matches": sum(bool(row.get("archive_day")) for row in rows),
            "timed_matches": sum(bool(row.get("kickoff_time")) for row in rows),
            "fixture_read_source": "R2_VERIFIED_SNAPSHOT"}


def nearby_fixtures(day, now, *, reads=None):
    from app.storage.v6610 import enabled
    if reads is None and enabled():
        from app.jobs.v6610_daily import web_state
        try:
            saved = web_state()
        except Exception:
            raise HTTPException(503, "R2_DAILY_INTEGRITY_OR_ACCESS") from None
        key = day.isoformat()
        rows = saved["days"].get(key, [])
        # tr.1 2026-27 is licence-covered by the approved Bzzoiro exception
        # (issue #201, BZZOIRO_LICENSE_EXCEPTIONS) and the home calendar fetches
        # it live under that licence. Only seasons without an approved licence
        # (e.g. 2027-28) stay explicitly blocked in the coverage report.
        from app.jobs.european_league_r2 import bzzoiro_archive_allowed
        blocked = [] if bzzoiro_archive_allowed("tr.1", _season(day)) else [
            {"league_id": "tr.1", "reason": "BLOCKED_SOURCE_LICENSE"}]
        return dict(day=key, season=_season(day), matches=rows, failures=[] if key in saved["days"]
                    else [{"reason": "NO_SNAPSHOT"}], blocked_leagues=blocked,
                    fixture_read_source="R2_VERIFIED_EXPERIMENTAL",
                    timed_matches=len(rows), publishable=False)
    if not -3 <= (day - now.astimezone(ISTANBUL).date()).days <= 7 or _season(day) not in SEASONS:
        raise HTTPException(422, detail="DAY_OUT_OF_WINDOW")

    def load():
        if reads is not None:
            return collect_fixtures(reads, day, now)
        try:
            store = open_read_store()
        except HTTPException:
            report = collect_fixtures(None, day, now)
            report["failures"].append({"league_id": "all", "reason": "R2_ARCHIVE_UNAVAILABLE"})
            return report
        try:
            if getenv("MA_ANALIZ_STORAGE_MODE") == "r2_only":
                try:
                    stored = stored_fixtures(store, day, now)
                except Exception:
                    LOGGER.warning("r2_daily_snapshot_read_failed")
                    raise HTTPException(503, detail="R2_DAILY_SNAPSHOT_UNVERIFIED") from None
                if stored is not None:
                    return stored
            report = collect_fixtures(ArchiveReads(store, limit=180), day, now)
            return {**report, "fixture_read_source": "SOURCE_OBSERVATION"}
        finally:
            store.client.close()

    with _FIXTURE_LOCK:
        return _FIXTURES.get((BUCKET, "verified-fixtures", day.isoformat(),
                              getenv("MA_ANALIZ_STORAGE_MODE", "legacy")), load)


@fixture_router.get("/daily")
def daily_fixture_feed(day: date, odds: bool = False):
    now = datetime.now(ISTANBUL)
    report = with_active_fixtures(nearby_fixtures(day, now), day, now)
    from app.api.cup_fixture_display import extend_report
    report = extend_report(report, day, now)
    from app.api.v781_live_scores import refresh
    report = refresh(report, day, now)
    if not odds:
        return report
    if day not in (now.date(),now.date()+timedelta(days=1)):
        raise HTTPException(422,detail="ODDS_LIST_DAY_SCOPE")
    from app.api.v742_odds_list import view
    status, summaries = view(day.isoformat(),report["matches"])
    from app.api.prematch_odds import supplement
    summaries, refresh_state = supplement(day, report["matches"], now, summaries)
    return {**report, "odds_status":status, "odds_refresh":refresh_state,
            "matches":[{**r,"odds_summary":summaries.get(r["id"])} for r in report["matches"]]}


@feed_router.get("/daily")
def daily_feed():
    now = datetime.now(ISTANBUL)
    hits = 1

    def read():
        nonlocal hits
        hits = 0
        store = open_read_store()
        try:
            def load_preview_fixtures(reads, day, as_of):
                return {**nearby_fixtures(day, as_of, reads=reads), "as_of": datetime.now(ISTANBUL)}

            return build_feed(store, now.date(), now, lambda: publication_rows(now.date()),
                              ai_configured=get_settings().groq_configured, preview_loader=load_preview_fixtures)
        finally:
            store.client.close()

    try:
        with _FEED_LOCK:
            report = _DAILY_FEED.get((BUCKET, "daily-predictions", now.date().isoformat()), read)
    except Exception:
        report = {"day": now.date().isoformat(), "status": "SOURCE_UNAVAILABLE",
                  "published": [], "statistical": [], "ai_configured": get_settings().groq_configured,
                  "metrics": {"r2_requests": 0}}
    finished_at = datetime.now(ISTANBUL)
    report["statistical"] = [row for row in report["statistical"] if row["delivery"] != "PREVIEW"
                             or not row["kickoff"] or archive_stamp(row["kickoff"]) > finished_at]
    if report["status"] == "AVAILABLE" and not (report["published"] or report["statistical"] or report.get("pending")):
        report["status"] = "NO_ELIGIBLE_FIXTURES"
    report["metrics"] = {**report["metrics"], "cached_records": hits * (len(report["published"]) + len(report["statistical"])),
                         "r2_requests": 0 if hits else report["metrics"]["r2_requests"]}
    LOGGER.info("daily_prediction_feed status=%s published=%d statistical=%d cache=%s r2_requests=%d",
                report["status"], len(report["published"]), len(report["statistical"]), bool(hits),
                report["metrics"]["r2_requests"])
    return report


@router.get("/model-evaluation")
def model_evaluation(scope_key: Annotated[tuple[str, str], Depends(scope)]):
    league, season = scope_key
    if league in CUP_IDS:
        raise HTTPException(422, detail="UNSUPPORTED_ARCHIVE_SCOPE")
    rows = load(league, season)
    now = datetime.now(ISTANBUL)
    targets = [row for row in rows if row["date"] < now.date().isoformat() and row["regulation"] is not None]
    # Production has no certified V3 publication ledger. Legacy paper predictions are a different model.
    result = model.evaluate(rows, targets=[row["id"] for row in targets], publications=[])
    return {**result, "league": league, "season": season, "match": None,
            "model_version": model.VERSION, "observation_cutoff": now.isoformat(),
            "sample_size": len(targets), "publications": [],
            "source_evidence": {"archive": "VERIFIED_R2_SOURCE_REPORTED", "publication_ledger": "NOT_CONFIGURED"},
            "excluded": {**result["excluded"], "KICKOFF_UNKNOWN": len(targets)},
            "limitations": ["EXCLUSION_REASONS_OVERLAP", "NO_VERIFIED_PREMATCH_PUBLICATIONS", "KICKOFF_UNKNOWN"]}
