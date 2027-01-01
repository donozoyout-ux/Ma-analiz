"""Bounded, display-only fixture fallback for the signed R2 web view.

Never writes R2, changes signed state, uses SQL, or creates predictions.
Only the reviewed Bzzoiro season and stable provider identities are accepted.
"""
from datetime import timedelta, timezone
from threading import Lock
from time import monotonic
from uuid import NAMESPACE_URL, uuid5

from app.archive.versioned_archive import CUPS, scope
from app.core.config import get_settings
from app.providers.base import ProviderRateLimited, ProviderAuthError, ProviderAccessRestricted
from app.providers.bzzoiro import BzzoiroProvider
from app.storage.r2_daily import IST, instant

SEASON = "2026-2027"
NAMES = {"uefa.cl": "Şampiyonlar Ligi", "uefa.el": "Avrupa Ligi", "uefa.ecl": "Konferans Ligi"}
NAMES.update({"be.1":"Pro League","de.bl1":"Bundesliga","en.pl":"Premier League",
              "es.1":"La Liga","it.1":"Serie A","fr.1":"Ligue 1"})
# V10.8 feed-scope expansion (issue #201): licensed Bzzoiro leagues already in
# the verified v72 archive (BZZOIRO_V108_ARCHIVE_LEAGUES) join the display and
# prediction feed. Labels match frontend/src/components/landing/historical-scope.tsx.
NAMES.update({"pt.1":"Primeira Liga","en.3":"League One","en.4":"League Two",
              "de.2":"2. Bundesliga","sco.1":"İskoçya Premiership","gr.1":"Super League"})
# V110 (account-holder request 2027-01-01): every European first division the
# Bzzoiro catalog covers, plus the second tiers of the biggest nations. Identities
# live in bzzoiro_reader.BZZOIRO_V110_*; discovery evidence in reports/V110_*.
NAMES.update({"at.1":"Avusturya Bundesliga","cz.1":"Çekya 1. Lig","dk.1":"Danimarka Superliga",
              "fi.1":"Finlandiya Veikkausliiga","pl.1":"Polonya Ekstraklasa","ro.1":"Romanya Superliga",
              "sk.1":"Slovakya Super Liga","se.1":"İsveç Allsvenskan","ch.1":"İsviçre Super League",
              "no.1":"Norveç Eliteserien","bg.1":"Bulgaristan Parva Liga",
              "it.2":"Serie B","fr.2":"Ligue 2","nl.2":"Eerste Divisie","pt.2":"Liga Portugal 2",
              "es.2":"Segunda División","tr.2":"Türkiye 1. Lig","sco.2":"İskoçya Championship"})
LIVE = {"LIVE", "IN_PLAY", "IN_PROGRESS", "1ST_HALF", "2ND_HALF", "HT", "HALFTIME", "EXTRA_TIME", "PENALTIES"}
FINAL = {"FINISHED", "FINAL", "FT"}
OTHER = {"SCHEDULED", "NOT_STARTED", "POSTPONED", "REPLACED", "CANCELLED", "CANCELED"}
BASE = "https://sports.bzzoiro.com/api/v2/"
TTL = 6 * 3600
FAILURE_TTL = 900
# NAMES carries 33 scoped leagues after the V110 expansion: every
# absent-from-report league is re-read per 6h TTL cycle x 4 cycles = 132
# baseline reads/day, plus failure retries (15 min FAILURE_TTL). The old 48
# budget was below baseline and starved the later leagues of every cycle, the
# primary cause of SOURCE_UNAVAILABLE coverage gaps. 300 covers baseline plus
# retry headroom and stays negligible against the licensed 7500/day quota
# (1500 reserve kept by the ops pipelines).
BUDGET = 300


def match_id(native):
    return str(uuid5(NAMESPACE_URL, f"ma-analiz/bzzoiro/match/{native}"))


def season_for(day):
    year = day.year - int(day.month < 7)
    return f"{year}-{year+1}"


def approved(row):
    """Check a cup row's provider identity, season, IDs and Istanbul date."""
    try:
        league = row["league_id"]
        if league not in NAMES:
            return False
        _, season = scope(league,SEASON)
        native = str(row["source_match_id"])
        teams = [row[s+"_provider_team_id"] for s in ("home", "away")]
        return (row["source"] == "bzzoiro" and row["season"] == SEASON
                and str(row["provider_season_id"]) == season and native.isdecimal() and int(native) > 0
                and row["id"] == match_id(native)
                and all(type(pid) is int and pid > 0 for pid in teams) and teams[0] != teams[1]
                and instant(row["kickoff_time"]).astimezone(IST).date().isoformat() == row["date"])
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def collect(provider, league, today, now):
    native, native_season = scope(league,SEASON)
    end = today + timedelta(days=6)
    page = provider.list_events(league_id=native, season_id=native_season,
                                date_from=today-timedelta(days=1), date_to=end, limit=200)
    results = page["results"]
    if page["next"] or type(page["count"]) is not int or page["count"] != len(results) or len(results) > 200:
        raise ValueError("CUP_INCOMPLETE_PAGE")
    rows, seen = [], set()
    for raw in results:
        mid = str(raw["id"])
        if (str(raw["league_id"]) != native or str(raw["season_id"]) != native_season
                or not mid.isdecimal() or int(mid) <= 0 or mid in seen):
            raise ValueError("CUP_IDENTITY_CONFLICT")
        seen.add(mid)
        status = str(raw["status"]).upper()
        if not raw.get("event_date") and status in {"POSTPONED", "CANCELLED", "CANCELED"}:
            continue
        kickoff = instant(raw["event_date"])
        day = kickoff.astimezone(IST).date()
        if not today <= day <= end or season_for(day) != SEASON:
            continue
        if status == "NOTSTARTED":
            status = "NOT_STARTED"
        if raw.get("replaced_by") and status != "POSTPONED":
            status = "REPLACED"
        if status not in LIVE | FINAL | OTHER:
            raise ValueError("CUP_UNKNOWN_STATUS")
        names = [raw[s+"_team"] for s in ("home", "away")]
        if any(not isinstance(n,str) or not n.strip() or len(n)>150 for n in names) or names[0]==names[1]:
            raise ValueError("CUP_INVALID_TEAMS")
        score = [raw.get(s+"_score") for s in ("home", "away")]
        if status not in LIVE | FINAL or not all(type(v) is int and 0 <= v <= 100 for v in score):
            score = None
        row = dict(id=match_id(mid), source="bzzoiro", source_match_id=mid, league_id=league,
                   league_name=NAMES[league], season=SEASON, provider_season_id=raw["season_id"],
                   date=day.isoformat(), home_team=names[0], away_team=names[1],
                   home_provider_team_id=raw["home_team_id"], away_provider_team_id=raw["away_team_id"],
                   kickoff_time=kickoff.isoformat(), status=status, score=score,
                   source_observed_at=now.isoformat(), display_only=True)
        if status in LIVE | FINAL:
            row.update(live_score_observed_at=now.isoformat(), live_score_status="OBSERVED")
        if not approved(row):
            raise ValueError("CUP_INVALID_IDENTITY")
        rows.append(row)
    return rows


class CupDisplayCache:
    """Single web process, reserve before HTTP; no persistent state or paid endpoints."""
    def __init__(self, provider_factory=BzzoiroProvider):
        self.provider_factory = provider_factory
        self.lock = Lock()
        self.entries = {}
        self.utc_day = None
        self.used = 0
        self.blocked = False

    def load(self, today, league, now):
        with self.lock:
            utc_day = now.astimezone(timezone.utc).date()
            if self.utc_day != utc_day:
                self.utc_day, self.used, self.blocked = utc_day, 0, False
                self.entries.clear()
            key = (today, league)
            saved = self.entries.get(key)
            if saved and monotonic()-saved[0] < (TTL if saved[1] else FAILURE_TTL):
                return saved[2]
            if self.blocked or self.used >= BUDGET or not get_settings().bzzoiro_api_key:
                return None
            provider = None
            self.used += 1
            try:
                provider = self.provider_factory(base_url=BASE, timeout_seconds=9 if league=="be.1" else 3,
                                                 daily_request_limit=BUDGET, cache_enabled=False)
                result = collect(provider, league, today, now)
                self.entries[key] = (monotonic(), True, result)
                return result
            except (ProviderRateLimited, ProviderAuthError, ProviderAccessRestricted):
                self.blocked = True
            except Exception:
                pass
            finally:
                if provider is not None:
                    provider.close()
            self.entries[key] = (monotonic(), False, None)
            return None


CACHE = CupDisplayCache()


def extend_report(report, day, now, *, cache=None, only=None):
    """Preserve signed observations; only fill missing approved display scopes."""
    from app.storage.v6610 import enabled
    if not enabled():
        return report
    today = now.astimezone(IST).date()
    if not today <= day <= today+timedelta(days=6) or season_for(day) != SEASON:
        return report
    cache = CACHE if cache is None else cache
    rows = list(report["matches"])
    present = {row.get("league_id") for row in rows}
    ids = {row["id"] for row in rows}
    failures = list(report.get("failures", []))
    for league in (CUPS if cache is not CACHE else NAMES):
        if any(b.get("league_id")==league for b in report.get("blocked_leagues", [])):
            continue
        if league in present or (only is not None and league != only):
            continue
        observed = cache.load(today, league, now)
        if observed is None:
            failures.append({"league_id":league,"reason":"CUP_DISPLAY_SOURCE_UNAVAILABLE"})
            continue
        scoped = [row for row in observed if row["date"] == day.isoformat()]
        if any(row["id"] in ids for row in scoped):
            failures.append({"league_id":league,"reason":"CUP_DISPLAY_ID_CONFLICT"})
            continue
        for original in scoped:
            row = dict(original)
            if row["status"] in LIVE and now-instant(row["source_observed_at"]) > timedelta(minutes=3):
                row["live_score_status"] = "STALE"
            rows.append(row)
        ids.update(row["id"] for row in scoped)
    return {**report, "matches":rows, "failures":failures}
