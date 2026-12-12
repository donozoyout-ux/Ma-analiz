"""Bounded, read-only fixture and final observations for the off-web worker."""
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import math
import re
from time import monotonic, sleep
from zoneinfo import ZoneInfo

import httpx

from app.providers.bzzoiro import BzzoiroProvider
from app.providers.result_sources import score, utc

ISTANBUL = ZoneInfo("Europe/Istanbul")
BZZ = "https://sports.bzzoiro.com/api/v2"
OL = "https://api.openligadb.de"
LICENCES = {"bzzoiro": "BSD Data License 4.0", "openligadb": "ODbL-1.0"}
LEAGUES = {
    7: "uefa.cl", 8: "uefa.el", 83: "uefa.ecl", 11: "tr.1", 5: "de.bl1",
    1: "en.pl", 3: "es.1", 4: "it.1", 6: "fr.1", 14: "be.1",
    2: "pt.1", 10: "nl.1", 13: "sco.1",
}
OPENLIGA = {
    "de.bl1": "bl1", "uefa.cl": "ucl", "uefa.el": "uel{year}",
    "uefa.ecl": "uecl{year}", "en.pl": "pl", "nl.1": "ERE",
}
STATS = (
    "home_corners", "away_corners", "first_half_home_corners", "first_half_away_corners",
    "home_yellow_cards", "away_yellow_cards", "home_red_cards", "away_red_cards",
    "referee", "odds", "handicap",
)


class SourceFailure(Exception):
    pass


def season_year(day):
    return day.year - (day.month < 7)


def status(raw):
    return {
        "notstarted": "SCHEDULED", "upcoming": "SCHEDULED", "inprogress": "LIVE",
        "live": "LIVE", "finished": "REPORTED_FINAL", "postponed": "POSTPONED",
        "canceled": "CANCELLED", "cancelled": "CANCELLED",
    }.get(raw, "UNKNOWN")


def observation(source, league, source_id, kickoff, home, away, state, full, half, **extra):
    if (type(source_id) is not int or source_id <= 0 or kickoff is None
            or any(not isinstance(team, str) or not team.strip() for team in (home, away))):
        raise ValueError("FIXTURE_SCHEMA")
    day = kickoff.astimezone(ISTANBUL).date()
    year = season_year(day)
    return dict(source=source, licence=LICENCES[source], league=league, season=f"{year}-{year + 1}",
                source_id=str(source_id), kickoff=kickoff.isoformat(), home=home.strip(), away=away.strip(),
                status=state, score=full, half_time=half, **extra)


def bzz_observation(raw, league):
    state = status(raw["status"])
    regulation = (
        state == "REPORTED_FINAL" and "extra_time_score" in raw and "penalty_shootout" in raw
        and raw["extra_time_score"] is None and raw["penalty_shootout"] is None
    )
    return observation(
        "bzzoiro", league, raw["id"], utc(raw["event_date"]), raw["home_team"], raw["away_team"], state,
        score(raw.get("home_score"), raw.get("away_score")) if regulation else None,
        score(raw.get("home_score_ht"), raw.get("away_score_ht")),
        home_provider_id=raw.get("home_team_id"), away_provider_id=raw.get("away_team_id"),
        source_season_id=raw.get("season_id"), referee_id=raw.get("referee_id"),
        url=f"{BZZ}/events/{raw['id']}/",
    )


def ol_observation(raw, league, shortcut, year):
    if raw["leagueShortcut"] != shortcut:
        raise ValueError("LEAGUE_SCOPE")

    def result(kind):
        values = [score(item.get("pointsTeam1"), item.get("pointsTeam2"))
                  for item in raw["matchResults"] if item.get("resultTypeID") == kind]
        return values[0] if values and values[0] is not None and all(v == values[0] for v in values) else None

    finished = raw["matchIsFinished"] is True
    return observation(
        "openligadb", league, raw["matchID"], utc(raw["matchDateTimeUTC"]),
        raw["team1"]["teamName"], raw["team2"]["teamName"],
        "REPORTED_FINAL" if finished else "SCHEDULED", result(2) if finished else None, result(1),
        url=f"{OL}/getmatchdata/{shortcut}/{year}",
    )


class Sources:
    def __init__(self, client, *, token=None, bzz_allowed=False, odds_allowed=False, limit=180):
        self.client = client
        self.token = token
        self.bzz_allowed = bzz_allowed
        self.odds_allowed = odds_allowed
        self.limit = limit
        self.calls = Counter()
        self.remaining = None
        self.reset_at = None
        self.blocked = set()
        self.last_bzz_call = 0.0
        self.report = []
        self.technical_errors = Counter()
        self.deadline = monotonic() + 180

    def get(self, source, url, params=None, *, raw=False):
        if monotonic() >= self.deadline:
            raise SourceFailure("SOURCE_TIME_BUDGET")
        if source in self.blocked:
            raise SourceFailure("RATE_LIMITED")
        if sum(self.calls.values()) >= self.limit:
            raise SourceFailure("RUN_QUOTA_EXHAUSTED")
        headers = {"Authorization": f"Token {self.token}"} if source == "bzzoiro" else {}
        for attempt in range(2):
            if sum(self.calls.values()) >= self.limit:
                raise SourceFailure("RUN_QUOTA_EXHAUSTED")
            if source == "bzzoiro":
                sleep(max(0.0, 0.26 - (monotonic() - self.last_bzz_call)))
                self.last_bzz_call = monotonic()
            self.calls[source] += 1
            try:
                response = self.client.get(url, params=params, headers=headers)
            except httpx.TransportError as exc:
                if attempt or source == "openligadb":
                    raise SourceFailure("NETWORK_ERROR") from exc
                sleep(0.5)
                continue
            if source == "bzzoiro":
                quota = re.fullmatch(r'"football";\s*r=(\d+);\s*t=(\d+)', response.headers.get("RateLimit", ""))
                if quota:
                    self.remaining, seconds = map(int, quota.groups())
                    self.reset_at = (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()
                    if self.remaining == 0:
                        self.blocked.add(source)
            if response.status_code == 429:
                self.blocked.add(source)
                raise SourceFailure("RATE_LIMITED")
            if response.status_code in (401, 403):
                raise SourceFailure("ACCESS_DENIED")
            if response.status_code == 404:
                raise SourceFailure("SOURCE_NOT_FOUND")
            if response.status_code >= 500 and not attempt and source not in self.blocked and source != "openligadb":
                sleep(0.5)
                continue
            if response.status_code != 200:
                raise SourceFailure("SOURCE_HTTP_ERROR")
            if raw:
                if len(response.content) > 150_000:
                    raise SourceFailure("SOURCE_BODY_LIMIT")
                return response.content
            try:
                return response.json()
            except ValueError as exc:
                raise SourceFailure("SOURCE_SCHEMA_ERROR") from exc
        raise SourceFailure("SOURCE_HTTP_ERROR")

    def bzz_fixtures(self, league_id, first, last):
        if not self.bzz_allowed:
            raise SourceFailure("LICENSE_BLOCKED")
        if not self.token:
            raise SourceFailure("SOURCE_NOT_CONFIGURED")
        league = LEAGUES[league_id]
        selected = []
        seen = set()
        for offset in range(0, 1000, 100):
            payload = self.get("bzzoiro", f"{BZZ}/events/", {
                "league_id": league_id, "date_from": (first - timedelta(days=1)).isoformat(),
                "date_to": (last + timedelta(days=1)).isoformat(), "limit": 100, "offset": offset,
            })
            rows = payload["results"]
            if not isinstance(rows, list) or len(rows) > 100:
                raise ValueError("BZZ_PAGE")
            for row in rows:
                if row["league_id"] != league_id or row["id"] in seen:
                    raise ValueError("BZZ_SCOPE_OR_DUPLICATE")
                seen.add(row["id"])
                item = bzz_observation(row, league)
                if first <= local_day(item) <= last:
                    selected.append(item)
            if payload["next"] is None:
                return selected
            if not rows:
                raise ValueError("BZZ_PAGE")
        raise SourceFailure("PAGINATION_LIMIT")

    def ol_fixtures(self, league, first, last):
        if league not in OPENLIGA:
            raise SourceFailure("UNSUPPORTED_LEAGUE")
        rows = []
        for year in sorted({season_year(first), season_year(last)}):
            shortcut = OPENLIGA[league].format(year=year)
            payload = self.get("openligadb", f"{OL}/getmatchdata/{shortcut}/{year}")
            if not isinstance(payload, list) or len(payload) > 1200:
                raise ValueError("OL_PAGE")
            # An absent/empty season is not evidence of a fixture-free day.
            if not payload:
                raise SourceFailure("SEASON_COVERAGE_UNAVAILABLE")
            seen = set()
            for raw in payload:
                item = ol_observation(raw, league, shortcut, year)
                if item["source_id"] in seen:
                    raise ValueError("OL_DUPLICATE")
                seen.add(item["source_id"])
                if first <= local_day(item) <= last:
                    rows.append(item)
        return rows

    def collect(self, first: date, last: date):
        observations = []
        for league_id, league in LEAGUES.items():
            for source, load in (("bzzoiro", lambda: self.bzz_fixtures(league_id, first, last)),
                                 ("openligadb", lambda: self.ol_fixtures(league, first, last))):
                try:
                    rows = load()
                    counts = Counter(local_day(row).isoformat() for row in rows)
                    self.report.append(dict(source=source, league=league, licence=LICENCES[source],
                                            status="AVAILABLE" if rows else "NO_MATCHES", counts=dict(counts)))
                    observations.extend(rows)
                except SourceFailure as exc:
                    self.report.append(dict(source=source, league=league, status=str(exc)))
                except (KeyError, TypeError, ValueError, AttributeError):
                    self.report.append(dict(source=source, league=league, status="SOURCE_SCHEMA_ERROR"))
        return observations

    def technical(self, item):
        if not self.bzz_allowed or not self.token or item["source"] != "bzzoiro":
            raise SourceFailure("TECHNICAL_SOURCE_UNAVAILABLE")
        url = item["url"]
        payload = self.get("bzzoiro", url + "stats/")
        if payload.get("event_id") != int(item["source_id"]):
            raise ValueError("STATS_SCOPE")
        info = BzzoiroProvider.enrich_from_statistics(dict.fromkeys(STATS), payload)
        referee_id = item.get("referee_id")
        related = []
        if type(referee_id) is int and referee_id > 0:
            related.append(("referee", lambda: self.referee(referee_id)))
        if self.odds_allowed:
            related.extend((("odds", lambda: self.odds(item)), ("handicap", lambda: self.handicap(item))))
        for field, load in related:
            try:
                info[field] = load()
            except SourceFailure as exc:
                self.technical_errors[f"{field}:{exc}"] += 1
            except (KeyError, TypeError, ValueError, AttributeError):
                self.technical_errors[f"{field}:SOURCE_SCHEMA_ERROR"] += 1
        return info

    def referee(self, referee_id):
        payload = self.get("bzzoiro", f"{BZZ}/referees/{referee_id}/")
        if payload.get("id") != referee_id:
            raise ValueError("REFEREE_SCOPE")
        name = payload.get("name")
        return name if isinstance(name, str) and name.strip() else None

    def odds(self, item):
        payload = self.get("bzzoiro", item["url"] + "odds/")
        if payload.get("event_id") != int(item["source_id"]):
            raise ValueError("ODDS_SCOPE")
        prices = {key: value for key, value in (payload.get("odds") or {}).items() if decimal_odds(value)}
        return {"prices": prices, "updated_at": payload.get("last_update_at")} if prices else None

    def handicap(self, item):
        event_id = int(item["source_id"])
        payload = self.get("bzzoiro", f"{BZZ}/odds/", {
            "event_id": event_id, "market": "asian_handicap", "limit": 200,
        })
        lines = {}
        for row in payload["results"]:
            if row["event_id"] != event_id or row["market"] != "asian_handicap":
                raise ValueError("HANDICAP_SCOPE")
            line, outcome, price = (row.get(key) for key in ("line", "outcome", "decimal_odds"))
            if (row.get("bookmaker_slug") != "consensus" or row.get("is_live") is True
                    or type(line) not in (int, float) or not math.isfinite(line)
                    or outcome not in ("HOME", "AWAY") or not decimal_odds(price)):
                continue
            lines.setdefault(line, {}).setdefault(outcome, {"value": price, "updated_at": row.get("updated_at")})
        pairs = [dict(line=line, home=parts["HOME"], away=parts["AWAY"])
                 for line, parts in sorted(lines.items()) if parts.keys() == {"HOME", "AWAY"}]
        return pairs or None

    def quota(self):
        return dict(run_limit=self.limit, requests=dict(self.calls), bzzoiro_remaining=self.remaining,
                    bzzoiro_reset_at=self.reset_at, rate_limited=sorted(self.blocked))


def decimal_odds(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 1


def local_day(item):
    return utc(item["kickoff"]).astimezone(ISTANBUL).date()
