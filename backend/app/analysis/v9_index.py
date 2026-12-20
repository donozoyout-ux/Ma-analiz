"""One read-only, lazily built comparison index for the two pinned packages."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
from operator import itemgetter
from os import getenv
from threading import Lock, Thread
from time import monotonic
from zoneinfo import ZoneInfo

from app.analysis.v9 import Game, examples, pair
from app.api import v751_history_coverage as pins

IST = ZoneInfo("Europe/Istanbul")


def historical_part(read, part):
    import pyarrow.parquet as pq
    data = read(part["key"])
    pins.require(len(data) == part["bytes"] and sha256(data).hexdigest() == part["sha256"])
    file = pq.ParquetFile(BytesIO(data))
    pins.require(file.metadata.num_rows == part["rows"])
    columns = ["date", "home_team", "away_team", "home_score", "away_score"]
    records = file.read(columns=columns, use_threads=False).to_pydict()
    games, seen, names = [], set(), {}
    for day, home, away, h, a in zip(*(records[c] for c in columns), strict=True):
        pins.require(day == date.fromisoformat(day).isoformat() and pair(h, a) is not None)
        pins.require(all(isinstance(x, str) and 0 < len(x) <= 150 for x in (home, away)) and home != away)
        key = day, *sorted((home, away))
        pins.require(key not in seen)
        seen.add(key)
        home, away = names.setdefault(home, home), names.setdefault(away, away)
        games.append((day, home, away, h, a, home, away))
    return list(examples(games, part["league"]))


def base_part(part, rows, now):
    games, old = [], []
    for r in rows:
        time = r["kickoff_utc"]
        home, away = r["home_provider_team_id"], r["away_provider_team_id"]
        score = pair(r["home_score"], r["away_score"])
        pins.require(time.tzinfo and score and home != away and all(type(n) is int and n>0 for n in (home,away)))
        if time >= now or not r.get('observed_at') or r["observed_at"] > now:
            continue
        day = time.astimezone(IST).date().isoformat()
        tech = {}
        observed = r.get("technical_observed_at")
        if isinstance(observed, str):
            observed = datetime.fromisoformat(observed)
        if observed and observed.tzinfo and observed <= now:
            for key, template in [('corners','{}_corners'), ('half_corners','first_half_{}_corners'),
                                  ('yellow','{}_yellow_cards'), ('red','{}_red_cards')]:
                counts = pair(r.get(template.format('home')), r.get(template.format('away')))
                if counts is not None:
                    tech[key] = counts
        games.append(Game(day, r["league"], r["home_team"], r["away_team"], score, home, away,
                          str(r["provider_match_id"]), r["season"], time.isoformat(), tech))
        old.append((day, r["home_team"], r["away_team"], *score, home, away))
    return games, list(examples(old, part["league"]))


def load_base(archive):
    pins.require(pins.is_approved_base_pin(archive.pin))
    now = datetime.now(timezone.utc)
    games, candidates = [], []
    def read(i):
        return base_part(archive.parts[i], archive.partition(i), now)
    with ThreadPoolExecutor(max_workers=3) as workers:
        for rows, pool in workers.map(read, range(len(archive.parts))):
            games.extend(rows)
            candidates.extend(pool)
    games.sort(key=lambda g:g.day, reverse=True)
    candidates.sort(key=itemgetter(0), reverse=True)
    return games, candidates


def load_history(archive, candidates):
    raw = archive.read("v75/history/"+pins.PIN+".json")
    base = {(p["league"],p["season"]):p["rows"] for p in archive.parts}
    pins.require(pins.is_approved_base_pin(archive.pin))
    verified = pins.decode(raw, pins.PIN, base, pins.BASE_COUNTS[archive.pin])
    parts = json.loads(raw)["parts"]
    pins.require(sum(p["bytes"] for p in parts) <= 8*1024*1024)
    combined = list(candidates)
    with ThreadPoolExecutor(max_workers=4) as workers:
        for batch in workers.map(lambda p: historical_part(archive.read, p), parts):
            combined.extend(batch)
    combined.sort(key=itemgetter(0), reverse=True)
    return combined, verified["additional_score_matches"]


class Index:
    """Swap in the expanded set only after every part passes. Back off on failures."""
    def __init__(self):
        self.lock = Lock()
        self.snapshot = ([], [], 0, 'COLD')
        self.retry = 0

    def build(self, archive):
        games, pool, _, _ = self.snapshot
        try:
            if not games:
                games, pool = load_base(archive)
            if getenv('MA_ANALIZ_V75_HISTORY_PIN') != pins.PIN:
                self.snapshot = games, pool, 0, 'BASE_ONLY'
                return
            self.snapshot = games, pool, 0, 'EXPANDING'
            expanded, count = load_history(archive, pool)
            self.snapshot = games, expanded, count, 'READY'
        except Exception:
            self.retry = monotonic()+1800
            self.snapshot = games, pool, 0, 'PARTIAL' if games else 'ERROR'

    def get(self, archive):
        with self.lock:
            games, pool, _, state = self.snapshot
            if state in ('COLD','ERROR','PARTIAL') and monotonic() >= self.retry:
                self.snapshot = games, pool, 0, 'EXPANDING' if games else 'LOADING'
                try:
                    Thread(target=self.build, args=(archive,), daemon=True).start()
                except RuntimeError:
                    self.snapshot = games, pool, 0, 'ERROR'
            return self.snapshot


INDEX = Index()
