"""Content-addressed Bzzoiro archive. CC0 and signed daily history are independent."""
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import json
import re

from app.archive.bzzoiro_reader import BZZOIRO_ARCHIVE_LEAGUE_IDS, BZZOIRO_ARCHIVE_SEASON_IDS
from app.jobs.european_league_r2 import bzzoiro_archive_allowed

CUPS = {"uefa.cl": ("7", "1112"), "uefa.el": ("8", "1269"), "uefa.ecl": ("83", "1606")}
PREFIX = "v72/bzzoiro/"


def digest(raw):
    return sha256(raw).hexdigest()


def encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()


def require(condition):
    if not condition:
        raise ValueError("INVALID_ARCHIVE")


def scope(league, season):
    if league in CUPS:
        require(season == "2026-2027")
        return CUPS[league]
    # Membership first so unmapped pairs fail cleanly, then the licence gate:
    # source_block plus the account-holder-approved Bzzoiro exception for
    # tr.1 2026-2027 (see european_league_r2.BZZOIRO_LICENSE_EXCEPTIONS).
    # The ARCHIVE mappings add the V10.8 expansion leagues; the daily
    # bulletin/calendar/raw pipelines keep using BZZOIRO_LEAGUE_IDS unchanged.
    require(league in BZZOIRO_ARCHIVE_LEAGUE_IDS)
    require((league, season) in BZZOIRO_ARCHIVE_SEASON_IDS)
    require(bzzoiro_archive_allowed(league, season))
    return BZZOIRO_ARCHIVE_LEAGUE_IDS[league], BZZOIRO_ARCHIVE_SEASON_IDS[league, season]


def fingerprint(parts):
    return digest(encode([p["sha256"] for p in parts]))


class Archive:
    def __init__(self, read, pin):
        require(re.fullmatch("[a-f0-9]{64}", pin))
        raw = read(PREFIX + pin + ".json")
        require(len(raw) <= 4_000_000 and digest(raw) == pin)
        m = json.loads(raw)
        require(m["schema"] == "bzzoiro/v72" and m["license"] == "bzzoiro")
        self.pin = pin
        self.parts = m["parts"]
        require(0 < len(self.parts) <= 500 and fingerprint(self.parts) == m["fingerprint"])
        require(sum(p["rows"] for p in self.parts) == m["rows"])
        seen = set()
        for p in self.parts:
            pair = p["league"], p["season"]
            scope(*pair)
            require(pair not in seen and p["license"] == "bzzoiro")
            seen.add(pair)
            require(re.fullmatch("[a-f0-9]{64}", p["sha256"]))
            require(p["key"] == PREFIX + p["sha256"] + ".parquet")
            require(0 < p["bytes"] <= 16_777_216 and 0 < p["rows"] <= 5000)
        ids = [mid for p in self.parts for mid, _ in p["index"]]
        require(len(ids) == len(set(ids)) == m["rows"])
        self.read = read
        self.partition = lru_cache(maxsize=4)(self._partition)

    def _partition(self, idx):
        import pyarrow.parquet as pq
        p = self.parts[idx]
        raw = self.read(p["key"])
        require(len(raw) == p["bytes"] and digest(raw) == p["sha256"])
        f = pq.ParquetFile(BytesIO(raw))
        require(f.metadata.num_rows == p["rows"])
        rows = f.read(use_threads=False).to_pylist()
        ids = set()
        for r in rows:
            require(r["provider"] == r["source_licence"] == "bzzoiro" and r["status"] == "FINISHED")
            require((r["league"], r["season"]) == (p["league"], p["season"]))
            require((r["league_id"], r["provider_season"]) == scope(r["league"], r["season"]))
            require(r["provider_match_id"] not in ids)
            ids.add(r["provider_match_id"])
        require([[r["provider_match_id"],r["kickoff_utc"].isoformat()] for r in rows] == p["index"])
        return rows

    def history(self, a, b, season=None, competition=None):
        for idx, p in enumerate(self.parts):
            if (season and season != p["season"]) or (competition and competition != p["league"]):
                continue
            if a in p["teams"] and b in p["teams"]:
                for row in self.partition(idx):
                    if {row["home_provider_team_id"], row["away_provider_team_id"]} == {a,b}:
                        yield row
