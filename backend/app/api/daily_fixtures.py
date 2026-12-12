"""Resolve dated fixtures independently of the historical R2 archive."""
from collections import Counter
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from functools import lru_cache, partial
from os import getenv
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.api.match_center import day_bounds, league_id, read_db
from app.models import ActiveMatch
from app.providers.result_sources import utc

import httpx

from app.analysis.r2_match_analysis import team_key
from app.api.r2_daily_bulletin import DOMESTIC_LEAGUES, _season, read_day
from app.api.source_bulletin import build_bulletin
from app.jobs.es_en_season_r2 import DownloadBudget, download
from app.jobs.european_league_r2 import read_source, source_block, source_for
from app.providers.openligadb import LICENCE, LICENCE_URL, OpenLigaDBProvider

ISTANBUL = ZoneInfo("Europe/Istanbul")
LEAGUE_ORDER = ("tr.1", "de.bl1", "be.1", "en.pl", "es.1", "it.1", "fr.1")
# Scoped, reviewed club identity. Never use fuzzy matching or reverse home/away.
BUNDESLIGA_NAMES = {"tsg hoffenheim": "tsg 1899 hoffenheim"}


def fixture_pair(row, league):
    names = tuple(team_key(row[side]) for side in ("home_team", "away_team"))
    return tuple(BUNDESLIGA_NAMES.get(name, name) for name in names) if league == "de.bl1" else names


@lru_cache(maxsize=16)
def approved_catalog(pin):
    with httpx.Client(trust_env=False) as client:
        receipt, rows = read_source(pin, download(pin, client, DownloadBudget(remaining_attempts=1),
                                                  timeout_seconds=4))
    return receipt, rows


def bundesliga_bulletin(day):
    return build_bulletin(day, leagues={"de.bl1"}, provider_factory=partial(OpenLigaDBProvider, timeout_seconds=4))


def collect_fixtures(store, day, now, *, catalog_loader=approved_catalog, live_loader=bundesliga_bulletin):
    season = _season(day)
    archived, failures, blocked = {}, [], []
    for league in LEAGUE_ORDER:
        if reason := source_block(league, season):
            blocked.append({"league_id": league, "reason": reason})
            continue
        try:
            archived[league] = read_day(store, league, season, day, with_receipt=True) if store is not None else []
        except Exception:
            archived[league] = []
            failures.append({"league_id": league, "reason": "ARCHIVE_PARTITION_UNAVAILABLE"})

    def load_pinned(league):
        pin = source_for(league, season)
        try:
            return league, (pin, *catalog_loader(pin))
        except Exception:
            return league, None

    catalogs = {}
    live = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        # An exact-day archive partition is preferred; Bundesliga also needs the
        # season's pair index to link actual kickoff dates that moved across days.
        qualified = [league for league, rows in archived.items() if not rows or league == "de.bl1"]
        requests = pool.map(load_pinned, qualified)
        today = now.astimezone(ISTANBUL).date()
        if "de.bl1" in archived and season == "2026-2027" and -3 <= (day - today).days <= 7:
            live_future = pool.submit(live_loader, today)
        else:
            live_future = None
        for league, result in requests:
            if result is None:
                failures.append({"league_id": league, "reason": "PINNED_SOURCE_UNAVAILABLE"})
            else:
                catalogs[league] = result
        if live_future is not None:
            try:
                live = live_future.result()
                if ("de.bl1" not in live["available_leagues"] or live.get("licence") != LICENCE
                        or live.get("licence_url") != LICENCE_URL):
                    raise ValueError("LIVE_SOURCE_NOT_VERIFIED")
            except Exception:
                live = {}
                failures.append({"league_id": "de.bl1", "reason": "TIMED_SOURCE_UNAVAILABLE"})

    live_pairs = {}
    for item in live.get("matches", []):
        if item["league_id"] != "de.bl1":
            continue
        try:
            start = datetime.fromisoformat(item["start_time"])
            observation = datetime.fromisoformat(item["source_observed_at"])
            native = str(item["provider_match_id"])
            if start.utcoffset() is None or observation.utcoffset() is None or not native.isdecimal():
                raise ValueError
            pair = fixture_pair(item, "de.bl1")
            live_pairs.setdefault(pair, []).append((item, start, observation))
        except (ValueError, TypeError, KeyError):
            failures.append({"league_id": "de.bl1", "reason": "TIMED_FIXTURE_INVALID"})

    result = []
    displaced = []
    for league, archive_rows in archived.items():
        pin, proof, catalog = catalogs.get(league, (None, None, []))
        if catalog and not archive_rows and max(row["date"] for row in catalog) < day.isoformat():
            failures.append({"league_id": league, "reason": "SOURCE_DATES_EXHAUSTED"})
        by_pair = {}
        for item in catalog:
            by_pair.setdefault(fixture_pair(item, league), []).append(item)
        by_archive = {}
        for item in archive_rows:
            by_archive.setdefault(fixture_pair(item, league), []).append(item)
        dates = {day: archive_rows}
        if league == "de.bl1":
            for pair, candidates in live_pairs.items():
                if len(candidates) != 1:
                    continue
                item, start, observation = candidates[0]
                if start.astimezone(ISTANBUL).date() != day:
                    continue
                known = by_pair.get(pair) or by_archive.get(pair) or []
                canonical = known[0] if len(known) == 1 else None
                archive_day = date.fromisoformat(canonical["date"]) if canonical else day
                if abs((archive_day - day).days) > 3:
                    canonical, archive_day = None, day
                if archive_day not in dates and store is not None:
                    try:
                        dates[archive_day] = read_day(store, league, season, archive_day, with_receipt=True)
                    except Exception:
                        dates[archive_day] = []
                        failures.append({"league_id": league, "reason": "LINKED_ARCHIVE_PARTITION_UNAVAILABLE"})
                matching = [r for r in dates.get(archive_day, []) if canonical and r["id"] == canonical["id"]
                            and fixture_pair(r, league) == pair]
                verified = matching[0] if len(matching) == 1 else None
                result.append({
                    "id": canonical["id"] if canonical else f"openligadb:{item['provider_match_id']}",
                    "league_id": league, "league_name": DOMESTIC_LEAGUES[league], "season": season,
                    "date": day.isoformat(), "archive_day": archive_day.isoformat() if verified else None,
                    "home_team": canonical["home_team"] if canonical else item["home_team"],
                    "away_team": canonical["away_team"] if canonical else item["away_team"],
                    "kickoff_time": start.astimezone(timezone.utc).isoformat(),
                    "kickoff_istanbul": start.astimezone(ISTANBUL).isoformat(),
                    "status": item["status"], "score": item.get("score"), "source": "OpenLigaDB",
                    "source_match_id": str(item["provider_match_id"]), "source_observed_at": observation.isoformat(),
                    "source_url": "https://api.openligadb.de/getmatchdata/bl1/2026",
                    "licence": LICENCE, "licence_url": LICENCE_URL,
                })
        day_rows = archive_rows or [row for row in catalog if row["date"] == day.isoformat()]
        counts = Counter(fixture_pair(row, league) for row in day_rows)
        if any(count > 1 for count in counts.values()):
            failures.append({"league_id": league, "reason": "AMBIGUOUS_FIXTURE_PAIR"})
        for item in day_rows:
            pair = fixture_pair(item, league)
            valid_live = live_pairs.get(pair, [])
            if counts[pair] != 1:
                continue
            if league == "de.bl1" and len(valid_live) == 1:
                source_day = valid_live[0][1].astimezone(ISTANBUL).date()
                if abs((source_day - day).days) <= 3:
                    if source_day != day:
                        displaced.append(item["id"])
                    continue
            receipt = item.get("archive_receipt")
            result.append({
                "id": item["id"], "league_id": league, "league_name": DOMESTIC_LEAGUES[league],
                "season": season, "date": day.isoformat(), "archive_day": day.isoformat() if receipt else None,
                "home_team": item["home_team"], "away_team": item["away_team"],
                "kickoff_time": None, "kickoff_istanbul": None, "status": "SOURCE_SCORE_REPORTED"
                if item["regulation"] is not None else "FIXTURE_ONLY", "score": item["regulation"],
                "source": "R2 / OpenFootball" if receipt else "OpenFootball",
                "source_match_id": item["source_match_id"], "source_url": item["source_url"],
                "source_revision": receipt["revision"] if receipt else pin.revision,
                "source_observed_at": receipt["observed_at"] if receipt else now.isoformat(),
                "source_sha256": receipt["raw_sha256"] if receipt else proof["raw_sha256"],
                "licence": item["licence"], "licence_url": item["licence_url"],
            })
    return {"day": day.isoformat(), "season": season, "matches": result, "failures": failures,
            "blocked_leagues": blocked, "partition_matches": sum(map(len, archived.values())),
            "linked_archive_matches": sum(row["archive_day"] is not None for row in result),
            "timed_matches": sum(row["kickoff_time"] is not None for row in result),
            "displaced_archive_ids": displaced}


SQL_DAY_LIMIT = 500
SOURCE_PROVIDERS = {"OpenLigaDB": "openligadb", "OpenFootball": "openfootball",
                    "R2 / OpenFootball": "openfootball"}
TERMINAL = {"FINISHED", "FT", "FINAL", "COMPLETED", "CANCELLED", "POSTPONED", "ABANDONED"}


def reconcile_active(report, rows):
    """Use an exact native ID and scoped identity checks. The source owns kickoff."""
    by_native = {(row.provider, row.provider_match_id): row for row in rows}
    linked = set()
    matches, failures = [], list(report["failures"])
    ids = Counter(fixture["id"] for fixture in report["matches"])
    native_ids = Counter((SOURCE_PROVIDERS.get(fixture["source"]), fixture["source_match_id"])
                         for fixture in report["matches"])
    for fixture in report["matches"]:
        league = fixture["league_id"]
        native_id = (SOURCE_PROVIDERS.get(fixture["source"]), fixture["source_match_id"])
        if ids[fixture["id"]] != 1 or native_ids[native_id] != 1:
            failures.append({"league_id": league, "reason": "AMBIGUOUS_CANONICAL_ID"})
            continue
        match = dict(fixture)
        active = by_native.get(native_id)
        if active:
            scoped = (league_id(active.league_id) == league and active.season == match["season"]
                      and fixture_pair({"home_team": active.home_team, "away_team": active.away_team}, league)
                      == fixture_pair(match, league))
            if not scoped or active.id in linked:
                failures.append({"league_id": league, "reason": "SQL_IDENTITY_CONFLICT"})
                match["schedule_conflict"] = True
            else:
                linked.add(active.id)
                match["sql_match_id"] = str(active.id)
                source_start = utc(match["kickoff_time"])
                if ((source_start and source_start != utc(active.start_time))
                        or (active.status in TERMINAL and match["status"] not in TERMINAL | {"SOURCE_SCORE_REPORTED"})):
                    match["schedule_conflict"] = True
                    failures.append({"league_id": league, "reason": "SQL_SCHEDULE_CONFLICT"})
        matches.append(match)
    return {**report, "matches": matches, "failures": failures,
            "sql_coverage": {"status": "AVAILABLE", "active_matches": len(rows),
                             "linked_matches": len(linked), "unmatched_matches": len(rows) - len(linked)}}


def with_active_fixtures(report, day, now):
    # V6.3 opt-in: daily fixtures already have source/R2 evidence. Do not
    # attempt PostgreSQL reconciliation in the source-only read path.
    if getenv("MA_ANALIZ_STORAGE_MODE") == "r2_only":
        return {**report, "fixture_storage_mode": "R2_SOURCE_ONLY",
                "sql_coverage": {"status": "DISABLED_R2_ONLY", "active_matches": None,
                                 "linked_matches": None, "unmatched_matches": None}}
    start, end = day_bounds(day, now=now)
    try:
        with contextmanager(read_db)() as session:
            rows = session.scalars(select(ActiveMatch).where(
                ActiveMatch.start_time >= start, ActiveMatch.start_time < end,
            ).order_by(ActiveMatch.id).limit(SQL_DAY_LIMIT + 1)).all()
            if len(rows) <= SQL_DAY_LIMIT:
                return reconcile_active(report, rows)
            status = "ROW_LIMIT"
    except Exception:
        status = "UNAVAILABLE"
    return {**report, "sql_coverage": {"status": status, "active_matches": None,
                                       "linked_matches": None, "unmatched_matches": None}}
