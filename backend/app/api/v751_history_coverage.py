"""Read-only aggregate coverage for the separately approved V7.5 history package.

No score rows, raw source evidence, training integration or writer is exposed.
"""
import json
import re
from functools import lru_cache
from hashlib import sha256
from os import getenv
from threading import Lock

from botocore.config import Config
from app.core.config import get_settings
from app.jobs.v667_transfer import BUCKET
from app.storage.r2 import R2ObjectStore

PIN = "9f7f460bc447c2eac21dbc5097047e20f6d335a240786296089f9bf960bd14ae"
BASE_PIN = "fa8bed7ce653704d27a7f459d58debf2ccd61042269575ccb58a39ec9acdfe82"
BASE_PLAN = "ad762774bbd59c3b68d02d5df11089cd1c419f2c9fba2eaa463ecdf8b28418dc"
LOCK = Lock()
LIMIT = 512_000


def require(ok):
    if not ok:
        raise ValueError("HISTORY_COVERAGE_INTEGRITY")


def decode(raw, pin, base):
    require(len(raw) <= LIMIT and sha256(raw).hexdigest() == pin)
    m = json.loads(raw)
    require(m["schema"] == "v75/history/1" and m["base_plan"] == BASE_PLAN)
    require(m["publishable"] is False and m["training"] is False)
    parts = m["parts"]
    require(isinstance(parts, list) and len(parts) == 177)
    scopes = set()
    count = 0
    league_seasons = []
    for p in parts:
        league, season, checksum = p["league"], p["season"], p["sha256"]
        require(re.fullmatch(r"[a-z0-9.]+", league) and ".." not in league)
        require(re.fullmatch(r"[0-9]{4}-[0-9]{4}", season))
        require(re.fullmatch(r"[a-f0-9]{64}", checksum))
        require(p["key"] == f"v75/history/{league}/{season}/{checksum}.parquet")
        require(type(p["rows"]) is int and 0 < p["rows"] <= 1200)
        require(type(p["bytes"]) is int and 0 < p["bytes"] <= 2_000_000)
        pair = league, season
        require(pair not in scopes and pair not in base)
        scopes.add(pair)
        count += p["rows"]
        league_seasons.append(dict(league=league, season=season, matches=p['rows'], source='score_only'))
    c = m["coverage"]
    require(sum(base.values()) == c["base"] == 6339)
    require(count == c["score_only"] == 67240 and c["combined"] == 73579)
    require(c["technical"] == 5291)
    for (league, season), rows in base.items():
        require(re.fullmatch(r'[a-z0-9.]+', league) and '..' not in league)
        require(re.fullmatch(r'[0-9]{4}-[0-9]{4}', season))
        require(type(rows) is int and rows > 0)
        league_seasons.append(dict(league=league, season=season, matches=rows, source='base'))
    league_seasons.sort(key=lambda row: (row['league'], row['season']))
    return dict(status="MANIFEST_VERIFIED", base_matches=6339, additional_score_matches=count,
                total_matches=6339+count, full_technical_matches=c['technical'],
                training=False, publishable=False, league_seasons=league_seasons)


@lru_cache(maxsize=1)
def cached(pin, base_pin):
    from app.api.routes import _archive
    base = _archive(base_pin)
    scopes = {(p["league"], p["season"]): p["rows"] for p in base.parts}
    store = R2ObjectStore(settings=get_settings(), client_config=Config(
        connect_timeout=3, read_timeout=5, retries={"total_max_attempts":1}))
    try:
        require(store.bucket == BUCKET)
        return decode(store.get_object_bounded("v75/history/"+pin+".json", LIMIT), pin, scopes)
    finally:
        store.client.close()


def coverage():
    if getenv("MA_ANALIZ_V75_HISTORY_PIN") != PIN or getenv("MA_ANALIZ_V72_MANIFEST_SHA") != BASE_PIN:
        return dict(status="NOT_CONFIGURED")
    try:
        with LOCK:
            return dict(cached(PIN, BASE_PIN))
    except Exception:
        return dict(status="ARCHIVE_UNAVAILABLE")
