"""One private virtual slip per scheduled window on the single Render web instance."""
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal
from http.client import HTTPSConnection
from itertools import combinations
import json
import logging
from math import prod
import os
from pathlib import Path
import re
from threading import Event, Thread
from zoneinfo import ZoneInfo

IST = ZoneInfo("Europe/Istanbul")
LOG = logging.getLogger(__name__)


def telegram(token, method, payload):
    # No URL logging, redirects or automatic retries, including on ambiguous timeouts.
    conn = HTTPSConnection("api.telegram.org", timeout=10)
    try:
        conn.request("POST", "/bot"+token+"/"+method, json.dumps(payload).encode(),
                     {"Content-Type":"application/json"})
        response = conn.getresponse()
        if response.status == 200:
            data = json.loads(response.read(65536))
            if data.get("ok") is True:
                return data["result"]
        if method == "getChat":
            LOG.warning("V101_TG CHAT_HTTP_%d", response.status)
        return {}
    finally:
        conn.close()


def private(token, chat):
    if not re.fullmatch(r"[1-9][0-9]{0,15}", chat):
        LOG.warning("V101_TG INVALID_CHAT_FORMAT")
        return False
    target = telegram(token, "getChat", {"chat_id":chat})
    return target.get("type") == "private" and str(target.get("id")) == chat


def choose(rows, items, quotes, now):
    from app.api.prematch_odds import instant, UPCOMING, MAX_AGE
    by_id = {r["id"]:r for r in rows}
    unique = Counter(r["id"] for r in rows)
    models = Counter(m["id"] for m in items)
    choices = []
    for m in items:
        key = m["id"]
        if unique[key]!=1 or models[key]!=1 or not quotes.get(key):
            continue
        r = by_id[key]
        latest = quotes[key]["latest"]
        kick = instant(m["kickoff"])
        sim = m["simulation"]
        if (r.get("status") not in UPCOMING or r.get("score") is not None or r.get("schedule_conflict")
                or r.get("regulation") is not None or r.get("live_score_observed_at")
                or kick.astimezone(IST).date()!=now.date() or kick<=now+timedelta(minutes=5)
                or instant(r["kickoff_time"])!=kick or (m["league"],m["home"],m["away"])!=(
                    r["league_id"],r["home_team"],r["away_team"])
                or not all(now-MAX_AGE<=instant(latest[k])<=now for k in ("provider_last_polled_at","observed_at"))
                or len(m["sample"])!=2 or min(m["sample"])<5 or not sim or sim["trials"]!=10000
                or sum(sim["outcomes"])!=10000 or min(sim["outcomes"])<0):
            continue
        for label,field,n in zip("1X2",("home_win","draw","away_win"),sim["outcomes"]):
            price = latest["odds"].get(field)
            if type(price) not in (int,float) or not 1 < price <= 4 or n<=0:
                continue
            name = " ".join((m["home"]+" – "+m["away"]).split())[:105]
            line = f"{kick.astimezone(IST):%H:%M}  {name} · MS {label} · {price}"
            choices.append((n/10000, Decimal(str(price)), key, line))
    best, text = -1, None
    top = sorted(choices,reverse=True)[:72]
    for size in (1,2,3):
        for group in combinations(top,size):
            if len({c[2] for c in group})!=size:
                continue
            total = prod(c[1] for c in group)
            score = prod(c[0] for c in group)
            if 3<=total<=4 and score>best:
                best = score
                text = (f"Sanal kupon · {now:%d.%m.%Y} · TSİ\n"+"\n".join(sorted(c[3] for c in group))
                        +f"\nToplam oran {total:.2f}\nSimülasyon · Oranlar değişebilir.")
    return text


def build(stop):
    from app.api.coupon_models import models, extend_report, nearby_fixtures
    from app.api.season_display import additional
    from app.api.prematch_odds import supplement
    now = datetime.now(IST)
    day = now.date()
    items = models(day)["items"]
    if not items:
        return None
    rows = list(extend_report(nearby_fixtures(day,now),day,now)["matches"])
    rows.extend(additional(str(day),rows))
    ids = {m["id"] for m in items}
    rows = [r for r in rows if r["id"] in ids]
    for _ in range(25):
        quotes, state = supplement(day,rows,datetime.now(IST),{})
        if state!="LOADING" or stop.wait(4):
            break
    return choose(rows,items,quotes,datetime.now(IST))


def deliver(token, chat, stop, directory=Path("/tmp")):
    if not private(token,chat):
        return "PRIVATE_UNAVAILABLE"
    text = build(stop)
    if not text or stop.is_set():
        return "SKIPPED"
    marker = directory / f"ma-private-{datetime.now(IST):%Y%m%d}"
    try:
        marker.touch(exist_ok=False,mode=0o600)
    except FileExistsError:
        return "ALREADY_ATTEMPTED"
    message = telegram(token,"sendMessage",{"chat_id":chat,"text":text,"protect_content":True})
    return "SENT" if message.get("message_id") else "UNCONFIRMED"


def run(token,chat,stop):
    started = datetime.now(IST)
    target = started.replace(hour=14,minute=30,second=0,microsecond=0)
    if target<=started:
        target += timedelta(days=1)
    try:
        LOG.warning("V101_TG %s","PRIVATE_READY" if private(token,chat) else "PRIVATE_UNAVAILABLE")
    except Exception:
        LOG.warning("V101_TG CHECK_FAILED")
    while not stop.wait(max(0,(target-datetime.now(IST)).total_seconds())):
        try:
            if datetime.now(IST) < target+timedelta(minutes=5):
                LOG.warning("V101_TG %s",deliver(token,chat,stop))
        except Exception:
            LOG.warning("V101_TG FAILED")
        target += timedelta(days=1)


def start():
    stop = Event()
    token, chat = (os.getenv(k,"").strip() for k in ("TELEGRAM_BOT_TOKEN","TELEGRAM_CHAT_ID"))
    if os.getenv("RENDER_SERVICE_ID")=="srv-dbu6sc0jo6nc738c8dqg" and token and chat:
        Thread(target=run,args=(token,chat,stop),daemon=True).start()
    return stop
