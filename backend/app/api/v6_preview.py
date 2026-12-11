"""Gated, read-only V6 bulletin and on-demand Python match analysis."""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
import json
import logging
from os import getenv
from threading import Lock
from time import monotonic

from fastapi import APIRouter, HTTPException, Query, Response

from app.analysis import local_model_selection, local_rating
from app.analysis.advanced_match_analysis import profile
from app.analysis.local_europe import Europe
from app.analysis.local_hybrid import HybridState
from app.api.daily_fixtures import ISTANBUL, with_active_fixtures
from app.api.daily_prediction import nearby_fixtures
from app.api.european_cups import EUROPEAN_CUPS, european_matches
from app.archive.v6_cc0 import APPROVED_MANIFEST_SHA256, TECHNICAL
from app.archive.v6_production import load_archive, team_identity
from app.core.config import get_settings
from app.jobs.v516_readiness import cutoff_at
from app.jobs.v511_inventory import pair
from app.jobs.v6_preview import format_profile

router = APIRouter(tags=["V6 read-only"])
logger = logging.getLogger(__name__)
_loader = ThreadPoolExecutor(max_workers=1, thread_name_prefix="v6-archive")
_lock = Lock()
_future = None
_requested_at = 0.0
_snapshot = None
_retry_at = 0.0


class Archive:
    def __init__(self, today):
        started = monotonic()
        rows, self.coverage = load_archive()
        self.rows = sorted(rows, key=lambda row: row["date"])
        self.teams = defaultdict(list)
        self.names = defaultdict(set)
        self.fields = Counter(score=len(rows))
        for row in self.rows:
            for side in ("home", "away"):
                key = local_rating.token(row, side)
                self.teams[key].append(row)
                self.names[row["league"], team_identity(row["league"], row[f"{side}_team"])[1]].add(key)
            for field in TECHNICAL:
                self.fields[field] += row.get(f"home_{field}") is not None and row.get(f"away_{field}") is not None
        self.today = today
        self.current = self._build_models(today)
        self.previous = None
        self.model_lock = Lock()
        self.tournament = local_model_selection.tournament(self.rows, today.isoformat())
        self.european_test = self.current[1].calibrated()
        logger.info("V6 verified archive ready (%d rows, %.2fs)", len(rows), monotonic() - started)

    def _build_models(self, day):
        cutoff = day.isoformat()
        return HybridState(self.rows, cutoff), Europe(self.rows, cutoff)

    def resolve(self, league, name, europe):
        if league.startswith("uefa."):
            resolved = europe.resolve({"league": league, "home_team": name,
                                       "home_identity": json.dumps(team_identity(league, name))}, "home")
            if resolved:
                return (resolved[0], "bzzoiro", resolved[1])
        key = (league, *team_identity(league, name))
        if key in self.teams:
            return key
        aliases = self.names.get((league, key[2]), ())
        return next(iter(aliases)) if len(aliases) == 1 else key

    def summary(self):
        hybrid, europe = self.current
        model = hybrid.model
        return {"status": "VERIFIED_R2_READ_ONLY", "rows": len(self.rows), "publishable": False,
                "archive_sha256": APPROVED_MANIFEST_SHA256, "archive_coverage": dict(self.fields),
                "archive_inputs": self.coverage, "europe": europe.report(),
                "model_tournament": self.tournament, "european_test": self.european_test,
                "ranking": {lg: model.rank(lg) for lg in sorted({key[0] for key in model.count})},
                "ledger_status": "PRODUCTION_LEDGER_UNAVAILABLE",
                "publication_status": "STRICT_AS_OF_EVIDENCE_UNAVAILABLE"}

    def analyze(self, fixture, today):
        day = min(today, date.fromisoformat(fixture["date"]))
        if day == self.today:
            hybrid, europe = self.current
        else:
            with self.model_lock:
                if self.previous is None or self.previous[0] != day:
                    self.previous = (day, self._build_models(day))
                hybrid, europe = self.previous[1]
        league = fixture["competition"]
        keys = [self.resolve(league, team["team"], europe) for team in fixture["teams"]]
        teams = []
        for key, entry in zip(keys, fixture["teams"], strict=True):
            name = entry["team"]
            observations = []
            for index, row in enumerate(self.teams.get(key, ())):
                side = "home" if local_rating.token(row, "home") == key else "away"
                observations.append({**row, f"{side}_team": name, "id": index,
                                     "observed_at": None, "technical_observed_at": None,
                                     "regulation": (row["home_score"], row["away_score"]),
                                     **{field: pair([row.get(f"home_{field}"), row.get(f"away_{field}")])
                                        for field in TECHNICAL}})
            result = format_profile(name, profile(observations, name, cutoff_at(day), False, 20), 0)
            result["technical"]["source"] = "BZZOIRO"
            result["rating"] = hybrid.model.team(key)
            result["status"] = "AVAILABLE" if result["windows"]["5"]["matches"] >= 5 else "INSUFFICIENT_DATA"
            teams.append(result)
        # Run the existing inference engine, with no selection from data that
        # lacks independent regulation/observation evidence. Do not publish
        # the local tournament's exploratory winners or frequency fallback.
        strict = (day == self.today and self.tournament.get("strict_as_of") is True
                  and self.tournament.get("publishable") is True)
        outcomes = hybrid.predict(*keys, self.tournament if strict else {}, day.isoformat())
        for market, output in outcomes.items():
            approved = strict and self.tournament["markets"].get(market, {}).get("decision") == "PUBLICATION_APPROVED"
            if not approved and min(output.get("team_samples", [0])) >= 5 and output.get("league_samples", 0) >= 30:
                outcomes[market] = {"status": "MODEL_PUBLICATION_THRESHOLD_NOT_MET", "probabilities": None}
        return {**fixture, "teams": teams, "hybrid": outcomes, "model_cutoff": day.isoformat(),
                "bot": {str(n): local_rating.comment(teams, n) for n in (5, 10, 20)},
                "europe_elo": europe.compare(*keys), "europe_diagnostics": europe.diagnose(*keys)}


def snapshot(today):
    global _future, _requested_at, _snapshot, _retry_at
    with _lock:
        now = monotonic()
        if _future is not None and _future.done():
            try:
                _snapshot = _future.result()
            except Exception as exc:
                logger.error("V6 archive verification failed (%s: %s)", type(exc).__name__,
                             str(exc) if isinstance(exc, ValueError) and str(exc).isidentifier() else "read failed")
                _retry_at = now + 15
            finally:
                _future = None
        if _snapshot is not None and _snapshot.today == today and now - _requested_at < 3600 and now >= _retry_at:
            return _snapshot
        if now < _retry_at:
            raise HTTPException(503, detail="V6_R2_UNAVAILABLE")
        if _future is None:
            _snapshot = None
            _future = _loader.submit(Archive, today)
            _requested_at = now
        return None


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


def bulletin(day, now):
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


@router.get("/v6-preview")
def v6_preview(response: Response, day: date | None = None, fixture_id: str | None = Query(None, max_length=128)):
    check_release()
    response.headers["Cache-Control"] = "no-store"
    now = datetime.now(ISTANBUL)
    day = day or now.date()
    if not -3 <= (day - now.date()).days <= 7:
        raise HTTPException(422, detail="DAY_OUT_OF_WINDOW")
    archive = snapshot(now.date())
    if archive is None:
        response.status_code = 202
        response.headers["Retry-After"] = "3"
        return {"status": "V6_VERIFYING_R2"}
    fixtures, issues, sql = bulletin(day, now)
    if fixture_id is not None:
        fixture = next((row for row in fixtures if row["id"] == fixture_id), None)
        if fixture is None:
            raise HTTPException(404, detail="V6_FIXTURE_UNAVAILABLE")
        return {"status": "VERIFIED_R2_MATCH_ANALYSIS", "fixture": archive.analyze(fixture, now.date())}
    return {"summary": {**archive.summary(), "day": day.isoformat(), "slots": len(fixtures) * 2,
                        "first_day": now.date() - timedelta(days=3), "last_day": now.date() + timedelta(days=7),
                        "bulletin_issues": issues, "sql_coverage": sql}, "fixtures": fixtures}
