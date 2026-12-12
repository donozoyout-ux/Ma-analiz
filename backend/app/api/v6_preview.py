"""Read-only V6 bulletin and bounded snapshot-backed analysis."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from contextlib import asynccontextmanager, contextmanager
from datetime import date, datetime, timedelta
from hashlib import sha256
import logging
from os import getenv
from threading import Lock
from time import monotonic

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Response
from sqlalchemy import select

from app.api import v6_daily
from app.api.daily_fixtures import ISTANBUL, with_active_fixtures
from app.api.daily_prediction import nearby_fixtures
from app.api.european_cups import EUROPEAN_CUPS, european_matches
from app.archive.v6_snapshot import configured_repository, encoded, snapshot_pin
from app.core.config import get_settings
from app.db.v6_daily import fixture_batches, matches

logger = logging.getLogger(__name__)
MATCH_IDENTITY_ISSUES = {"AMBIGUOUS_MATCH_IDENTITY", "IDENTITY_CONFLICT", "FINAL_IDENTITY_OR_KICKOFF_CONFLICT"}


class BoundedWork:
    def __init__(self, name, workers, entries):
        self.executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix=name)
        self.workers = workers
        self.entries = entries
        self.cache = OrderedDict()
        self.lock = Lock()

    def completed(self, key):
        with self.lock:
            entry = self.cache.get(key)
        if entry is not None and entry[1].done():
            return entry[1].result()
        return None

    def get(self, key, load, *, ttl, wait):
        with self.lock:
            now = monotonic()
            entry = self.cache.get(key)
            if entry is not None:
                expiry, future = entry
                if not future.done() or expiry > now:
                    self.cache.move_to_end(key)
                else:
                    entry = None
            if entry is None:
                if sum(not item.done() for _, item in self.cache.values()) >= self.workers:
                    return None
                future = self.executor.submit(load)
                self.cache[key] = (now + ttl, future)
                if len(self.cache) > self.entries:
                    oldest = next(k for k, (_, item) in self.cache.items() if item.done())
                    self.cache.pop(oldest)
        try:
            return future.result(timeout=wait)
        except TimeoutError:
            if future.done():
                return future.result()
            return None
        except Exception:
            # Briefly share the error across requests, then retry the same pin.
            with self.lock:
                entry = self.cache.get(key)
                if entry is not None and entry[1] is future:
                    self.cache[key] = (min(entry[0], now + 15), future)
            raise


_bulletins = BoundedWork("v6-bulletin", workers=2, entries=24)
_analyses = BoundedWork("v6-analysis", workers=2, entries=32)
_catalog = BoundedWork("v6-snapshot-catalog", workers=1, entries=3)
_NO_POSTGRES_BULLETIN = object()


@asynccontextmanager
async def lifespan(app):
    # Give the daily bulletin a head start when PostgreSQL publication is enabled.
    # Startup itself does not wait for PostgreSQL, R2, or other providers.
    if getenv("V6_READ_ONLY_ENABLED") == "1" and getenv("V6_DAILY_READ_ENABLED") == "1":
        day = datetime.now(ISTANBUL).date()
        _bulletins.get(("postgres", day), lambda: prepared_bulletin(day), ttl=30, wait=0)
    yield


router = APIRouter(tags=["V6 read-only"], lifespan=lifespan)


def check_release():
    settings = get_settings()
    if (getenv("V6_READ_ONLY_ENABLED") != "1" or settings.app_env != "production"
            or getenv("MA_ANALIZ_WEB_READ_ONLY") != "true"):
        raise HTTPException(404, detail="V6_READ_ONLY_DISABLED")
    if settings.auto_retention_delete_enabled or settings.operational_delete_enabled:
        raise HTTPException(503, detail="V6_READ_ONLY_GUARDS_UNSAFE")


def _fixture(row, league, day):
    identifier = row.get("id") or f"{league}:{row['provider_match_id']}"
    return {"id": str(identifier), "date": day.isoformat(), "competition": league,
            "kickoff": row.get("kickoff_time") or row.get("start_time"), "fixture_status": row["status"],
            "teams": [{"team": row[f"{side}_team"]} for side in ("home", "away")]}


def legacy_bulletin(day, now):
    domestic = with_active_fixtures(nearby_fixtures(day, now), day, now)
    failures = [*domestic["failures"], *domestic["blocked_leagues"]]
    fixtures = [_fixture(row, row["league_id"], day) for row in domestic["matches"] if not row.get("schedule_conflict")]
    for slug, cup in EUROPEAN_CUPS.items():
        try:
            result = european_matches(slug, day)
        except HTTPException as exc:
            failures.append({"league_id": cup["league_id"], "reason": exc.detail})
            continue
        fixtures.extend(_fixture(row, cup["league_id"], day) for row in result["matches"])
    return fixtures, failures, domestic["sql_coverage"]


def postgres_bulletin(day):
    with contextmanager(v6_daily.read_connection)() as db:
        first, end = v6_daily.start(day), v6_daily.start(day + timedelta(days=1))
        columns = (matches.c.id, matches.c.league, matches.c.kickoff, matches.c.home, matches.c.away,
                   matches.c.status, matches.c.quarantine)
        rows = db.execute(select(*columns).where(matches.c.kickoff >= first, matches.c.kickoff < end)
                          .order_by(matches.c.kickoff, matches.c.id).limit(401)).mappings().all()
        if len(rows) > 400:
            raise HTTPException(503, detail="SOURCE_SCOPE_LIMIT")
        if not rows and not db.scalar(select(fixture_batches.c.id).where(
            fixture_batches.c.applied_at.is_not(None),
            fixture_batches.c.collected_at < end,
            fixture_batches.c.last_day >= day,
        ).limit(1)):
            return None
        recent = v6_daily.last(db, ("fixtures", "fixture-recheck"))
        coverage = recent["report"].get("coverage", []) if recent else []
    issues = [{"league_id": row["league"], "reason": row["status"]} for row in coverage
              if row["status"] not in {"AVAILABLE", "NO_MATCHES", "UNSUPPORTED_LEAGUE"}]
    fixtures = [_fixture(dict(id=row["id"], kickoff_time=row["kickoff"].isoformat(),
                              home_team=row["home"], away_team=row["away"], status=row["status"]),
                         row["league"], day) for row in rows
                if (row["quarantine"] or {}).get("reason") not in MATCH_IDENTITY_ISSUES]
    return fixtures, issues, {"status": "AVAILABLE", "active_matches": len(rows), "source": "V6_DAILY_POSTGRES"}


def prepared_bulletin(day):
    try:
        return postgres_bulletin(day) or _NO_POSTGRES_BULLETIN
    except HTTPException:
        return _NO_POSTGRES_BULLETIN


def bulletin(day, now):
    if getenv("V6_DAILY_READ_ENABLED") == "1":
        result = _bulletins.get(("postgres", day), lambda: prepared_bulletin(day), ttl=30, wait=1.0)
        if result is not _NO_POSTGRES_BULLETIN:
            return result
    return _bulletins.get(("legacy", day), lambda: legacy_bulletin(day, now), ttl=180, wait=0.65)


def pending(response):
    response.status_code = 202
    response.headers["Retry-After"] = "3"
    return {"status": "V6_VERIFYING_R2"}


def snapshot_config():
    return tuple(getenv(flag, "") for flag in ("V6_ANALYSIS_SNAPSHOT_SHA256", "V6_ANALYSIS_SNAPSHOT_CHANNEL",
                                                "V6_ANALYSIS_SNAPSHOT_DIR"))


def analyze_from_snapshot(pin, local_root, cutoff, fixture):
    from app.archive.v6_snapshot_analysis import FixtureSnapshot

    return FixtureSnapshot(configured_repository(pin, local_root), cutoff, fixture).public()


def snapshot_catalog(day, config):
    def load():
        pin = snapshot_pin(*config)
        repo = configured_repository(pin, config[2])
        return pin, repo.day(day)["summary"]

    return _catalog.get((config, day), load, ttl=60, wait=0)


def warm_catalog(day, config):
    try:
        snapshot_catalog(day, config)
    except Exception as exc:
        logger.debug("V6 summary snapshot unavailable (%s)", type(exc).__name__)


@router.get("/v6-preview")
def v6_preview(response: Response, background_tasks: BackgroundTasks,
               day: date | None = None, fixture_id: str | None = Query(None, max_length=128)):
    check_release()
    response.headers["Cache-Control"] = "no-store"
    now = datetime.now(ISTANBUL)
    today = now.date()
    day = day or today
    if not -3 <= (day - today).days <= 7:
        raise HTTPException(422, detail="DAY_OUT_OF_WINDOW")
    result = bulletin(day, now)
    if result is None:
        return pending(response)
    fixtures, issues, sql = result
    config = snapshot_config()
    if fixture_id is not None:
        fixture = next((row for row in fixtures if row["id"] == fixture_id), None)
        if fixture is None and sql.get("source") == "V6_DAILY_POSTGRES":
            # Legacy links may still carry an OpenLigaDB or archived fixture ID.
            fallback = _bulletins.get(("legacy", day), lambda: legacy_bulletin(day, now), ttl=180, wait=0.1)
            if fallback is None:
                return pending(response)
            fixture = next((row for row in fallback[0] if row["id"] == fixture_id), None)
        if fixture is None:
            raise HTTPException(404, detail="V6_FIXTURE_UNAVAILABLE")
        if not any(config[:2]):
            raise HTTPException(503, detail="V6_R2_UNAVAILABLE")
        cutoff = min(today, day)
        try:
            # Explicit pin can proceed directly. Channel discovery is bounded and cached.
            catalog = snapshot_catalog(cutoff, config) if not config[0] else (config[0], None)
            if catalog is None:
                return pending(response)
            pin = catalog[0]
            key = (pin, config[2], cutoff, sha256(encoded(fixture)).hexdigest())
            analyzed = _analyses.get(
                key, lambda: analyze_from_snapshot(pin, config[2], cutoff, fixture),
                                     ttl=300, wait=0.7)
        except Exception as exc:
            logger.warning("V6 snapshot analysis failed (%s)", type(exc).__name__)
            raise HTTPException(503, detail="V6_R2_UNAVAILABLE") from exc
        if analyzed is None:
            return pending(response)
        return {"status": "VERIFIED_R2_MATCH_ANALYSIS", "fixture": analyzed}

    summary = None
    if any(config[:2]):
        try:
            completed = _catalog.completed((config, today))
            summary = completed[1] if completed else None
        except Exception as exc:
            logger.debug("V6 summary snapshot unavailable (%s)", type(exc).__name__)
        background_tasks.add_task(warm_catalog, today, config)
    if summary is None:
        summary = {"status": "V6_BULLETIN_READY", "rows": 0, "ranking": {}, "publishable": False,
                   "ledger_status": "PRODUCTION_LEDGER_UNAVAILABLE",
                   "publication_status": "STRICT_AS_OF_EVIDENCE_UNAVAILABLE"}
    return {"summary": {**summary, "day": day.isoformat(), "slots": len(fixtures) * 2,
                        "first_day": today - timedelta(days=3), "last_day": today + timedelta(days=7),
                        "bulletin_issues": issues, "sql_coverage": sql},
            "fixtures": fixtures}
