"""Archive only today's public observations. No signed release, training or state replacement."""
from datetime import datetime
import gzip
from hashlib import sha256
import json
from os import getenv
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

IST = ZoneInfo("Europe/Istanbul")
HOST = "https://ma-analiz-2.onrender.com/api/v1/"
BUCKET = "sdfgdsgdg"
LIMIT = 4_000_000


def collect(now, get):
    day = now.astimezone(IST).date().isoformat()
    data = get("fixtures/daily?day="+day+"&odds=true")
    calendar = get("home-calendar")
    if calendar["day"] != day or not isinstance(data["matches"], list) or len(data["matches"]) > 500:
        raise ValueError("DAY_SCOPE")
    fixtures, seen = [], set()
    for item in data["matches"]:
        if item["date"] != day or item.get("schedule_conflict"):
            continue
        if not item["id"] or item["id"] in seen:
            raise ValueError("DUPLICATE")
        seen.add(item["id"])
        fixtures.append({k:item[k] for k in ("id","league_id","home_team","away_team","kickoff_time",
            "kickoff_utc","status","score","regulation","live_stats","odds_summary","source_observed_at") if k in item})
    display = {}
    for league in ("tr.1","nl.1","en.2","be.1"):
        rows = calendar["leagues"].get(league)
        if rows is None:
            continue
        if not isinstance(rows, list) or len(rows) > 100:
            raise ValueError("CALENDAR_SCOPE")
        display[league] = [{k:r[k] for k in ("day","home","away","time","source","kickoff","preview","halves")
                            if k in r} for r in rows if r["day"] == day]
    if not fixtures and not any(display.values()):
        return None
    return dict(schema="v10-observations-1", day=day, observed_at=now.isoformat(),
                fixtures=fixtures, calendar=display, publishable=False)


def persist(client, doc, now):
    if doc is None:
        return "EMPTY"
    if now.tzinfo is None:
        raise ValueError("TIMEZONE")
    local = now.astimezone(IST)
    day = local.date().isoformat()
    observed = datetime.fromisoformat(doc["observed_at"])
    if (doc["day"]!=day or doc["publishable"] is not False or doc["schema"]!="v10-observations-1"
            or observed.tzinfo is None or observed>now or observed.astimezone(IST).date()!=local.date()
            or (now-observed).total_seconds()>600):
        raise ValueError("OUT_OF_SCOPE")
    raw = json.dumps(doc, sort_keys=True, separators=(",",":"), allow_nan=False).encode()
    if len(raw)>LIMIT:
        raise ValueError("SIZE")
    body = gzip.compress(raw, mtime=0)
    key = f"v10/daily/{day}/{local.hour//8}.json.gz"
    created = True
    try:
        client.put_object(Bucket=BUCKET, Key=key, Body=body, ContentType="application/gzip",
                          Metadata={"sha256":sha256(body).hexdigest()}, IfNoneMatch="*")
    except Exception as e:
        if getattr(e,"response",{}).get("ResponseMetadata",{}).get("HTTPStatusCode")!=412:
            raise
        created = False
    result = client.get_object(Bucket=BUCKET, Key=key)
    stream = result["Body"]
    try:
        stored = stream.read(LIMIT+1)
    finally:
        stream.close()
    if (len(stored)>LIMIT or result["Metadata"]["sha256"]!=sha256(stored).hexdigest()
            or (created and stored!=body)):
        raise ValueError("READBACK")
    return "CREATED_VERIFIED" if created else "EXISTING_UNCHANGED"


def run():
    import boto3
    import httpx
    from botocore.config import Config
    url = urlsplit(getenv("R2_ENDPOINT",""))
    if (url.scheme!="https" or not re.fullmatch(r"[a-f0-9]{32}(?:\.(?:eu|fedramp))?\.r2\.cloudflarestorage\.com",url.netloc)
            or url.path not in ("","/") or url.query or url.fragment or getenv("R2_BUCKET")!=BUCKET
            or not getenv("R2_ACCESS_KEY_ID") or not getenv("R2_SECRET_ACCESS_KEY")):
        raise ValueError("CONFIG")
    with httpx.Client(timeout=90,follow_redirects=False) as http:
        def get(path):
            with http.stream("GET",HOST+path) as response:
                response.raise_for_status()
                payload = bytearray()
                for chunk in response.iter_bytes():
                    payload.extend(chunk)
                    if len(payload)>LIMIT:
                        raise ValueError("SIZE")
                return json.loads(payload)
        doc = collect(datetime.now(IST), get)
    if doc is None:
        return "EMPTY"
    client = boto3.client("s3",region_name="auto",endpoint_url=getenv("R2_ENDPOINT"),
                          aws_access_key_id=getenv("R2_ACCESS_KEY_ID"),
                          aws_secret_access_key=getenv("R2_SECRET_ACCESS_KEY"),
                          config=Config(retries={"total_max_attempts":1},s3={"addressing_style":"path"}))
    try:
        return persist(client,doc,datetime.now(IST))
    finally:
        client.close()


if __name__=="__main__":
    try:
        print("V10_DAILY", run())
    except Exception as exc:
        print("V10_DAILY_FAILED",type(exc).__name__,getattr(exc,"response",{}).get("Error",{}).get("Code","")
              if isinstance(getattr(exc,"response",{}),dict) else getattr(exc.response,"status_code",0))
        raise SystemExit(1)
