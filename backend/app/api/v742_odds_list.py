"""One pinned day-summary GET for the odds-list display; no per-fixture requests."""
from datetime import datetime, timezone
from functools import lru_cache
from threading import RLock
from os import getenv
import json

from botocore.config import Config
from app.core.config import get_settings
from app.jobs.v667_transfer import BUCKET
from app.storage.r2 import R2ObjectStore
from app.storage import v742_odds_summary as summary

_LOCK=RLock()


@lru_cache(maxsize=4)
def cached(day,pin,history_pin):
    store=R2ObjectStore(settings=get_settings(),client_config=Config(
        connect_timeout=3,read_timeout=5,retries={"total_max_attempts":1}))
    try:
        if store.bucket!=BUCKET:
            raise ValueError("BUCKET_SCOPE")
        raw=store.get_object_bounded(summary.summary_key(day,pin),summary.MAX_SUMMARY)
        return summary.decode(raw,day,pin,history_pin,datetime.now(timezone.utc))
    finally:
        store.client.close()


def view(day,fixtures,*,now=None,pins=None,history_pins=None,read=None):
    try:
        if pins is None and getenv("MA_ANALIZ_V75") == "1":
            from app.storage.v6610 import batch
            extra=batch().get("v75",{})
            pins,history_pins=extra.get("summary"),extra.get("history")
        pins=json.loads(getenv("MA_ANALIZ_V742_ODDS_LIST_PINS","{}")) if pins is None else pins
        history_pins=json.loads(getenv("MA_ANALIZ_V741_ODDS_PINS","{}")) if history_pins is None else history_pins
        if not isinstance(pins,dict) or not isinstance(history_pins,dict) or len(pins)>8 or len(history_pins)>8:
            raise ValueError("PIN_SCOPE")
        if day not in pins or day not in history_pins:
            return "NO_PIN",{}
        pin,hp=pins[day],history_pins[day]
        if read is None:
            with _LOCK:
                entries=cached(day,pin,hp)
        else:
            raw=read(summary.summary_key(day,pin),summary.MAX_SUMMARY)
            entries=summary.decode(raw,day,pin,hp,now or datetime.now(timezone.utc))
        result=summary.for_fixtures(entries,fixtures)
        return ("AVAILABLE" if result else "NO_OBSERVATIONS"),result
    except Exception:
        return "ARCHIVE_UNAVAILABLE",{}
