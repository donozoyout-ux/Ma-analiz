"""Optional selected-fixture display. Read only, explicit day pins, no public bulk endpoint."""
import json
from os import getenv
from datetime import datetime, timezone

from botocore.config import Config
from app.storage.r2 import R2ObjectStore
from app.storage import v741_odds as archive
from app.jobs.v667_transfer import BUCKET
from app.core.config import get_settings


def view(fixture, *, now=None, pins=None, read=None):
    try:
        if pins is None and getenv("MA_ANALIZ_V75") == "1":
            from app.storage.v6610 import batch
            pins=batch().get("v75",{}).get("history")
        pins=json.loads(getenv("MA_ANALIZ_V741_ODDS_PINS","{}")) if pins is None else pins
        if not isinstance(pins,dict) or len(pins)>8:
            raise ValueError("PIN_SCOPE")
        if not pins:
            return {"status":"NOT_CONFIGURED","observations":[]}
        if fixture.get("schedule_conflict") or fixture.get("status") in {"POSTPONED","CANCELLED","CANCELED","REPLACED","UNCONFIRMED"}:
            return {"status":"FIXTURE_UNAVAILABLE","observations":[]}
        i=archive.identity(fixture)
        pin=pins.get(i["day"])
        if not pin:
            return {"status":"NO_PIN","observations":[]}
        now=now or datetime.now(timezone.utc)
        if read is not None:
            rows=archive.read_match(read,i["day"],pin,i,now)
        else:
            store=R2ObjectStore(settings=get_settings(),client_config=Config(
                connect_timeout=3,read_timeout=5,retries={"total_max_attempts":1}))
            try:
                if store.bucket!=BUCKET:
                    raise ValueError("BUCKET_SCOPE")
                rows=archive.read_match(store.get_object_bounded,i["day"],pin,i,now)
            finally:
                store.client.close()
        return dict(status="AVAILABLE" if rows else "NO_OBSERVATIONS",source="bzzoiro_consensus",
                    kickoff=i["kickoff"],observations=archive.display_rows(rows))
    except Exception:
        # A missing/conflicting odds archive must not break the signed model/H2H report.
        return {"status":"ARCHIVE_UNAVAILABLE","observations":[]}
