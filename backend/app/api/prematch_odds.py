"""On-demand pre-match consensus observations for today's and tomorrow's UI.

One process-local queue, one reader. No scheduled polling, durable writes,
raw provider payloads in responses, or unsigned observations in the archive.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import os
from threading import Lock, Thread
from time import sleep

import httpx

from app.archive.versioned_archive import scope
from app.core.config import get_settings
from app.jobs.v74_consensus_pilot import BASE, MIN_REMAINING, instant, normalize, quota
from app.storage import v6610
from app.storage.v741_odds import IST, LEAGUES, identity
from app.storage.v742_odds_summary import point

DAILY_LIMIT = 480
MAX_PENDING = 80
MAX_BYTES = 32_768
COLD_RETRY = timedelta(minutes=20)
MAX_AGE = timedelta(hours=8)
UPCOMING = {"NOT_STARTED", "UPCOMING", "TIMED", "SCHEDULED"}


def fixture_key(row, day, now):
    """Require a server-owned canonical fixture including native team and season IDs."""
    if (day not in (now.astimezone(IST).date(), now.astimezone(IST).date()+timedelta(days=1))
            or row.get("date") != day.isoformat() or row.get("schedule_conflict")
            or row.get("score") is not None or row.get("regulation") is not None
            or row.get("live_score_observed_at") or row.get("status") not in UPCOMING):
        return None
    try:
        if row.get("calendar_fixture"):
            from app.api.season_display import odds_key
            key = odds_key(row)
            return key if key and key[1]>now else None
        i = identity(row)
        league, season = scope(i["league"], row["season"])
        kickoff = instant(i["kickoff"])
        if (str(row["provider_season_id"]) != season or str(LEAGUES[i["league"]]) != league
                or kickoff <= now or i["event_id"] > 2**63-1):
            return None
        return i["event_id"], kickoff, i["home_id"], i["away_id"], league, season
    except (KeyError, ValueError, AttributeError, TypeError, OverflowError):
        return None


class Pause(Exception):
    pass


def request(client, event_id):
    """Single allowed free endpoint, redirects and retries disabled."""
    with client.stream("GET", BASE + str(event_id) + "/odds/") as response:
        if response.status_code in (401, 402, 403, 429):
            raise Pause
        response.raise_for_status()
        try:
            if quota(response.headers) <= MIN_REMAINING:
                raise Pause
        except ValueError:
            raise Pause from None
        if response.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            raise ValueError("ODDS_CONTENT_TYPE")
        raw = bytearray()
        for block in response.iter_bytes():
            raw.extend(block)
            if len(raw) > MAX_BYTES:
                raise ValueError("ODDS_BODY_LIMIT")
    return json.loads(raw)


def observation(payload, key, now):
    event_id, kickoff = key[:2]
    row = normalize(payload, event_id, kickoff, now)
    polled = instant(row["provider_last_polled_at"])
    if now - polled > MAX_AGE or now >= kickoff:
        raise ValueError("ODDS_STALE")
    data = point(row)
    summary = dict(first=data, latest=data, observations=1, distinct_polls=1)
    # Respect the provider's next publication window. Bound refreshes on busy match days.
    interval = timedelta(minutes=30 if kickoff-now < timedelta(hours=2) else 60)
    due = now + interval
    if payload.get("next_update_at"):
        due = max(due, min(instant(payload["next_update_at"]), now+timedelta(hours=4)))
    return min(kickoff, due, polled+MAX_AGE), summary


def utcnow():
    return datetime.now(timezone.utc)


class DisplayOdds:
    """Coalesce page loads, reserve quota before transport and stop on access/quota errors."""
    def __init__(self):
        self.lock = Lock()
        self.pending = {}
        self.current = None
        self.cache = {}
        self.history = {}
        self.day = None
        self.used = 0
        self.paused = False
        self.running = False

    def rollover(self, now):
        day = now.astimezone(timezone.utc).date()
        if day != self.day:
            self.day, self.used, self.paused = day, 0, False
        self.history = {k:v for k,v in self.history.items() if k[1]>now}
        self.cache = {k:v for k,v in self.cache.items() if v[0] > now}

    def take(self, now):
        with self.lock:
            self.rollover(now)
            if self.paused or self.used >= DAILY_LIMIT:
                self.pending.clear()
            while self.pending:
                key = next(iter(self.pending))
                del self.pending[key]
                if key[1] <= now:
                    continue
                self.current = key
                self.used += 1
                return key
            self.running = False
            return None

    def run(self):
        try:
            token = get_settings().bzzoiro_api_key.get_secret_value()
            with httpx.Client(headers={"Authorization": "Token " + token, "Accept":"application/json",
                                       "User-Agent":"MacAnaliz/8.6"}, timeout=4, follow_redirects=False) as client:
                while (key := self.take(utcnow())) is not None:
                    stop = False
                    try:
                        payload = request(client, key[0])
                        entry = observation(payload, key, utcnow())
                    except Pause:
                        stop, entry = True, None
                    except Exception:
                        # No response bodies, tokens, or raw request details in logs.
                        entry = (utcnow()+COLD_RETRY, None)
                    with self.lock:
                        if entry is not None:
                            data = entry[1]
                            if data:
                                last = data['latest']
                                prior = self.history.get(key)
                                if prior and instant(last['provider_last_polled_at']) > instant(prior['latest']['provider_last_polled_at']):
                                    data.update(first=prior['first'], observations=prior['observations']+1,
                                                distinct_polls=prior['distinct_polls']+1)
                                elif prior:
                                    entry = entry[0], prior
                                self.history[key] = entry[1]
                            self.cache[key] = entry
                        self.paused = stop
                        self.current = None
                    if not stop:
                        sleep(1)
        except Exception:
            with self.lock:
                self.pending.clear()
                self.paused, self.running, self.current = True, False, None

    def view(self, day, fixtures, now, pinned):
        result = dict(pinned)
        counts = Counter(row.get("id") for row in fixtures)
        keyed = [(f["id"], k) for f in fixtures if f.get("id") and counts[f["id"]] == 1
                 and f["id"] not in result and (k := fixture_key(f, day, now)) is not None]
        if not keyed:
            return result, "IDLE"
        with self.lock:
            self.rollover(now)
            loading = False
            for mid, key in keyed:
                if key in self.cache:
                    cached = self.cache[key][1]
                    if cached:
                        result[mid] = cached
                elif key == self.current or key in self.pending:
                    loading = True
                elif (not self.paused and self.used+len(self.pending) < DAILY_LIMIT
                      and len(self.pending) < MAX_PENDING):
                    self.pending[key] = None
                    loading = True
            if self.pending and not self.running:
                self.running = True
                try:
                    Thread(target=self.run, name="display-odds", daemon=True).start()
                except RuntimeError:
                    self.running = False
                    self.pending.clear()
                    return result, "PAUSED"
            state = "LOADING" if loading else "PAUSED" if self.paused or self.used >= DAILY_LIMIT else "IDLE"
            return result, state


CACHE = DisplayOdds()


def supplement(day, fixtures, now, pinned):
    if (not v6610.enabled() or os.getenv("MA_ANALIZ_PREMATCH_ODDS","1") != "1"
            or not get_settings().bzzoiro_api_key):
        return pinned, "DISABLED"
    return CACHE.view(day, fixtures, now, pinned)
