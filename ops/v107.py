"""Append-only, experimental V10.7 tracking. No changes to signed forecasts."""
import gzip
import json
import math
import os
import re
import sys
import time
from collections import Counter
from datetime import datetime, timedelta
from hashlib import sha256
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

IST = ZoneInfo("Europe/Istanbul")
HOST = "https://ma-analiz-2.onrender.com/api/v1/"
BUCKET = "sdfgdsgdg"
ROOT = "v107/"
REPORT = ROOT + "reports/"
MAX = 8_000_000
KEY = re.compile(r"v107/(analysis/\d{4}-\d{2}-\d{2}/[0-9]{13}|reports/[0-9]{13}|telegram/\d{4}-\d{2}-\d{2})\.json\.gz")
ID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")

# V110 technical coupon markets (account-holder request 2027-01-02): corners,
# cards, first-half corners. Bzzoiro quotes no price for these, so the slip
# carries model-implied odds (source:"model"); settlement reads the realised
# total from coupon-final technical=1. A missing total stays pending, never guessed.
PRICED_MARKETS = ("1X2", "OVER_1_5", "OVER_2_5", "OVER_3_5", "BTTS")
TECH_MARKETS = {"KORNERS_8_5", "CARDS_3_5", "HALF_CORNERS_3_5"}
TECH_LINE = {"KORNERS_8_5": 8.5, "CARDS_3_5": 3.5, "HALF_CORNERS_3_5": 3.5}


def instant(s):
    t = datetime.fromisoformat(s)
    if t.tzinfo is None:
        raise ValueError("timezone")
    return t.astimezone(IST)


def client():
    import boto3
    from botocore.config import Config
    url = urlsplit(os.environ["R2_ENDPOINT"])
    if (url.scheme != "https" or not re.fullmatch(r"[a-f0-9]{32}(?:\.(?:eu|fedramp))?\.r2\.cloudflarestorage\.com",url.netloc)
            or url.path not in ("","/") or url.query or url.fragment or os.environ["R2_BUCKET"] != BUCKET):
        raise ValueError("config")
    return boto3.client("s3",region_name="auto",endpoint_url=url.geturl(),
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
        config=Config(retries={"total_max_attempts":2},s3={"addressing_style":"path"}))


def read(s3,key):
    if not KEY.fullmatch(key):
        raise ValueError("scope")
    obj=s3.get_object(Bucket=BUCKET,Key=key)
    with obj["Body"] as stream:
        data=stream.read(MAX+1)
    if len(data)>MAX or sha256(data).hexdigest()!=obj["Metadata"]["sha256"]:
        raise ValueError("integrity")
    return json.loads(gzip.decompress(data))


def create(s3,key,doc):
    if not KEY.fullmatch(key):
        raise ValueError("scope")
    data=gzip.compress(json.dumps(doc,allow_nan=False,separators=(",",":")).encode(),mtime=0)
    if len(data)>MAX or len(gzip.decompress(data))>16_000_000:
        raise ValueError("size")
    s3.put_object(Bucket=BUCKET,Key=key,Body=data,IfNoneMatch="*",ContentType="application/gzip",
                  Metadata={"sha256":sha256(data).hexdigest()})
    if read(s3,key)!=doc:
        raise ValueError("readback")


def ranking(f,model):
    # Same three families and stable tie order as the match card.
    p=(f.get("calendar_model") or {}).get("probabilities") or {}
    def valid(values,n):
        return (isinstance(values,list) and len(values)==n and
                all(type(x) in (int,float) and 0<=x<=1 for x in values) and abs(sum(values)-1)<.001)
    if all(valid(p.get(k),n) for k,n in (("1X2",3),("OVER_2.5",2),("BTTS",2))):
        ms=p["1X2"]
        h,d=[math.floor(x/sum(ms)*100+.5) for x in ms[:2]]
        d=min(100-h,d)
        values=[h,d,100-h-d]
        over,btts=[math.floor(p[k][1]*100+.5) for k in ("OVER_2.5","BTTS")]
    else:
        if not model or (model["league"],model["home"],model["away"],instant(model["kickoff"]))!=(
                f["league_id"],f["home_team"],f["away_team"],instant(f["kickoff_time"])):
            return []
        s=model.get("simulation")
        if (not s or len(model["sample"])!=2 or not all(type(n)==int and n>=5 for n in model["sample"])
                or len(model["latest"])!=2 or not all(x<f["date"] for x in model["latest"])
                or s["trials"]!=10000 or len(s["outcomes"])!=3 or sum(s["outcomes"])!=10000):
            return []
        nums=[*s["outcomes"],s["over25"],s["btts"]]
        if not all(type(x)==int and 0<=x<=10000 for x in nums):
            return []
        *values,over,btts=[(x+50)//100 for x in nums]
    return sorted([dict(market=k,index=v.index(max(v)),percent=max(v)) for k,v in
                   (("1X2",values),("OVER_2_5",[100-over,over]),("BTTS",[100-btts,btts]))],
                  key=lambda r:-r["percent"])


def capture(rows,fixtures,models,now):
    counts=Counter(f["id"] for f in fixtures)
    mc=Counter(m["id"] for m in models)
    by_id={m["id"]:m for m in models if mc[m["id"]]==1}
    for f in fixtures:
        uid=f["id"]
        if (uid in rows or counts[uid]!=1 or not ID.fullmatch(uid) or f.get("schedule_conflict")
                or f.get("score") is not None or f.get("regulation") is not None or f.get("live_score_observed_at")
                or f.get("status") not in ("TIMED","NOT_STARTED","SCHEDULED","UPCOMING")
                or not f.get("kickoff_time") or f["date"]!=str(now.date())):
            continue
        kickoff=instant(f["kickoff_time"])
        if kickoff.date()!=now.date() or kickoff<=now+timedelta(minutes=5):
            continue
        choices=ranking(f,by_id.get(uid))
        if choices:
            rows[uid]=dict(id=uid,day=f["date"],home=f["home_team"],away=f["away_team"],league=f["league_id"],
                           kickoff=kickoff.isoformat(),locked=now.isoformat(),primary=choices[0],alternatives=choices[1:])


def _tech_value(final,key):
    """Realised technical total (corners / cards / half-corners) from a final,
    or None when the data is absent so the leg stays pending - never guessed."""
    def pair(field):
        v=final.get(field)
        return (v[0]+v[1]) if isinstance(v,list) and len(v)==2 and all(type(n)==int and 0<=n<=100 for n in v) else None
    if key=="KORNERS_8_5":
        return pair("corners")
    if key=="CARDS_3_5":
        y,r=pair("yellow"),pair("red")
        return None if y is None or r is None else y+r
    if key=="HALF_CORNERS_3_5":
        return pair("half_corners")
    return None


def result(row,final,now):
    if not final or final.get("source")!="BZZOIRO_FINAL" or any(row[k]!=final.get(k) for k in ("id","league","home","away")):
        return None
    kickoff=instant(row["kickoff"])
    if (instant(row["locked"])>=kickoff or instant(final["kickoff"])!=kickoff or now<kickoff+timedelta(hours=3)):
        return None
    score=final.get("score")
    if not isinstance(score,list) or len(score)!=2 or not all(type(n)==int and 0<=n<=100 for n in score):
        return None
    key=row["primary"]["market"]
    if key in TECH_MARKETS:
        total=_tech_value(final,key)
        if total is None:
            return None
        return dict(score=score,won=(1 if total>TECH_LINE[key] else 0)==row["primary"]["index"],
                    checked=now.isoformat(),source=final["source"],technical=key,total=total)
    a,b=score
    actual={"1X2":0 if a>b else 1 if a==b else 2,"OVER_2_5":int(a+b>2),"BTTS":int(a*b>0),
            "OVER_1_5":int(a+b>1),"OVER_3_5":int(a+b>3)}
    if key not in actual:
        return None
    return dict(score=score,won=actual[key]==row["primary"]["index"],checked=now.isoformat(),source=final["source"])


def stats(rows):
    cnt=Counter(r.get("result",{}).get("won") for r in rows)
    return dict(correct=cnt[True],incorrect=cnt[False],pending=cnt[None])


def summary(rows,coupons,today):
    report={}
    for n in (1,7,30,90):
        start=str(today-timedelta(days=n-1))
        subset=[r for r in rows.values() if start<=r["day"]<=str(today)]
        slips=[]
        for day,day_rows in coupons.items():
            if start<=day<=str(today):
                # V110: rows of one themed day may belong to several coupons;
                # each coupon is its own slip. Legacy rows (no "coupon" tag)
                # form the single per-day slip, preserving history.
                groups={}
                for p in day_rows:
                    groups.setdefault(p.get("coupon",0),[]).append(p)
                for picks in groups.values():
                    results=[p.get("result",{}).get("won") for p in picks]
                    slips.append({"result":{"won":False if False in results else True if all(results) else None}})
        report[str(n)]=dict(overall=stats(subset),coupons=stats(slips),leagues={
            league:stats(r for r in subset if r["league"]==league) for league in {r["league"] for r in subset}})
    return report


def get(path):
    import httpx
    for delay in (0,6,12):
        time.sleep(delay)
        try:
            response=httpx.get(HOST+path,timeout=45,follow_redirects=False)
            if response.status_code==429:
                break
            if response.status_code>=500:
                continue
            response.raise_for_status()
            if len(response.content)>MAX:
                raise ValueError("api size")
            return response.json()
        except httpx.TransportError:
            continue
    raise RuntimeError("api unavailable")


def _coupon_picks(day,locked,picks,ci,theme):
    if (not 1<=len(picks)<=5 or len({p["id"] for p in picks})!=len(picks)
            or not 3<=math.prod(p["odds"] for p in picks)<=4):
        raise ValueError("coupon")
    rows=[]
    for p in picks:
        t=datetime.fromtimestamp(p["kickoff"]/1000,IST)
        market=p["market"]
        if market in PRICED_MARKETS:
            valid=p["source"]=="observed" and p["index"] in range(3 if market=="1X2" else 2)
        elif market in TECH_MARKETS:
            valid=p["source"]=="model" and p["index"] in range(2)
        else:
            valid=False
        if (t<=locked or str(t.date())!=day or not ID.fullmatch(p["id"]) or not valid
                or not p["odds"]>1):
            raise ValueError("pick")
        row=dict(id=p["id"],day=day,league=p["league"],home=p["home"],away=p["away"],
                 locked=locked.isoformat(),kickoff=t.isoformat(),odds=p["odds"],
                 primary=dict(market=p["market"],index=p["index"],percent=p["model"]["probability"]*100))
        if ci is not None:
            row["coupon"]=ci
            row["theme"]=theme
        rows.append(row)
    return rows


def coupon(doc):
    day=doc["day"]
    locked=instant(doc["locked"])
    if day!=str(locked.date()):
        raise ValueError("coupon")
    if "coupons" in doc:
        # V110 (account-holder feedback 2027-01-01/02): one delivery carries
        # several themed coupons (priced gol/kg/sonuc + technical korner/kart/
        # ilk-yari-korner). Each coupon keeps its own 3-4 odds window and
        # settles as its own slip; the stored document stays a flat row list,
        # rows tagged with coupon index + theme. Cap 8 = current six themes + headroom.
        coupons=doc["coupons"]
        if not isinstance(coupons,list) or not 1<=len(coupons)<=8:
            raise ValueError("coupon")
        rows=[]
        seen=set()
        for ci,c in enumerate(coupons):
            theme=c.get("theme")
            if not isinstance(theme,str) or not re.fullmatch(r"[a-z0-9_]{1,20}",theme) or theme in seen:
                raise ValueError("coupon")
            seen.add(theme)
            rows+=_coupon_picks(day,locked,c["picks"],ci,theme)
        return rows
    return _coupon_picks(day,locked,doc["picks"],None,None)


def calendar_finals(fixtures,day):
    """Display-only Bzzoiro calendar. Never query the restricted archive for tr.1."""
    counts=Counter(f["id"] for f in fixtures)
    return {f["id"]:dict(id=f["id"],league="tr.1",home=f["home_team"],away=f["away_team"],
                         kickoff=f["kickoff_time"],score=f["score"],source="BZZOIRO_FINAL")
            for f in fixtures if f.get("league_id")=="tr.1" and f.get("calendar_fixture") is True
            and f.get("date")==day and f.get("status") in ("FINISHED","FT","FINAL")
            and not f.get("schedule_conflict") and counts[f["id"]]==1
            and f.get("score") is not None and f.get("kickoff_time")}


def snapshot(f,fetch):
    uid,day=f["id"],f["date"]
    path="local-archive/"+uid
    report=fetch(path+"/insights?day="+day+"&size=10&venue=all&competition=all")
    names=[f["home_team"],f["away_team"]]
    if (report.get("id")!=uid or report.get("teams")!=names or report.get("day")!=day
            or report.get("state")!="READY" or report.get("cutoff")!=day
            or report.get("publishable") or report.get("training")
            or len(report.get("metrics",[]))!=2 or len(report.get("sample",[]))!=2
            or not all(type(n) is int and 0<=n<=10 for n in report["sample"])):
        return None
    # The poll state belongs to the server that computed this snapshot.
    report["technical"]="IDLE"
    profiles=None
    if f.get("calendar_fixture"):
        profile=fetch(path+"?day="+day)
        if profile.get("id")==uid and [p["name"] for p in profile["teams"]]==names:
            profiles=profile["teams"]
    now=datetime.now(IST)
    if now>=instant(f["kickoff_time"]) or str(now.date())!=day:
        return None
    return dict(at=now.isoformat(),league=f["league_id"],kickoff=f["kickoff_time"],report=report,profiles=profiles)


def analyses(s3):
    now=datetime.now(IST)
    day=str(now.date())
    prefix=ROOT+"analysis/"+day+"/"
    keys=s3.list_objects_v2(Bucket=BUCKET,Prefix=prefix,MaxKeys=1).get("Contents",[])
    items=read(s3,keys[0]["Key"])["items"] if keys else {}
    fixtures=get("fixtures/daily?day="+day)["matches"]
    counts=Counter(f["id"] for f in fixtures)
    queue=[f for f in fixtures if f.get("date")==day and ID.fullmatch(f["id"]) and counts[f["id"]]==1
           and not f.get("schedule_conflict") and f.get("status") in ("TIMED","NOT_STARTED","SCHEDULED","UPCOMING")
           and f.get("score") is None and f.get("regulation") is None and not f.get("live_score_observed_at")
           and f.get("kickoff_time") and instant(f["kickoff_time"])>now+timedelta(minutes=5)]
    queue.sort(key=lambda f:(f["id"] in items,instant(f["kickoff_time"])))
    limit=time.monotonic()+420
    changes=errors=0
    eligible=len(queue)
    queue=queue[:80]
    import httpx
    with httpx.Client(timeout=15,follow_redirects=False) as http:
        def fetch(path):
            response=http.get(HOST+path)
            response.raise_for_status()
            if len(response.content)>500000:
                raise ValueError("size")
            return response.json()
        for attempt in range(3):
            if not queue or time.monotonic()>limit or errors>=6:
                break
            if attempt:
                time.sleep(35)
            retry=[]
            for f in queue:
                if time.monotonic()>limit or errors>=6:
                    break
                uid=f["id"]
                old=items.get(uid)
                try:
                    row=snapshot(f,fetch)
                    if not row:
                        if instant(f["kickoff_time"])>datetime.now(IST):
                            retry.append(f)
                        continue
                    if old and old["kickoff"]==row["kickoff"] and old["league"]==row["league"] and old["report"]["teams"]==row["report"]["teams"]:
                        if old["report"]==row["report"] and old.get("profiles")==row["profiles"]:
                            continue
                    items[uid]=row
                    changes+=1
                except Exception as exc:
                    errors+=1
                    if getattr(getattr(exc,"response",None),"status_code",None)==429:
                        retry.clear()
                        break
                    retry.append(f)
            queue=retry
    if changes:
        key=prefix+str(9999999999999-int(datetime.now(IST).timestamp()*1000))+".json.gz"
        create(s3,key,dict(schema=1,day=day,items=items))
    print("V107_ANALYSES",day,"eligible",eligible,"saved",changes,"total",len(items),"errors",errors)
    if eligible and not items:
        raise RuntimeError("No analyses available")


BZZOIRO_EVENTS = "https://sports.bzzoiro.com/api/v2/events/"
TR_LEAGUE_ID = "11"      # Türkiye Süper Lig (Bzzoiro league id)
TR_SEASON_ID = "1539"    # 2026-2027 (cross-verified: reports/V10.8_season_discovery.json)
TR_MIN_REMAINING = 1500  # quota reserve, same convention as the v74 pilot


def fixture_uid(bzzoiro_id):
    """The feed/report fixture UUID derived from a Bzzoiro event id.

    Same derivation the display stack uses (uuid5 over the namespaced
    source id), verified against the live report row for event 216084.
    """
    return str(uuid5(NAMESPACE_URL, "ma-analiz/bzzoiro/match/" + str(bzzoiro_id)))


def tr_finals(day, token):
    """One licensed read-only GET for a single-day tr.1 window.

    Account-holder approval (2026-12-20, issue #201): the Bzzoiro API Data
    Usage and License v4.0 covers tr.1 2026-2027. Settlement-only source; it
    never writes and never touches the blocked bulletin/archive-write paths.
    Fail-closed: missing token, quota/auth problems or unexpected shapes all
    return {} - rows stay pending and nothing is ever guessed.
    """
    if not token or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day or ""):
        return {}
    import httpx
    try:
        with httpx.Client(timeout=20, follow_redirects=False) as client:
            resp = client.get(BZZOIRO_EVENTS,
                              params={"league_id": TR_LEAGUE_ID, "season_id": TR_SEASON_ID,
                                      "date_from": day, "date_to": day, "limit": 200},
                              headers={"Authorization": "Token " + token, "Accept": "application/json",
                                       "User-Agent": "MacAnaliz-v107-tr-settlement/1"})
        if resp.status_code in (401, 402, 403, 429):
            return {}
        resp.raise_for_status()
        remaining = re.search(r'^"football";r=(\d+);t=\d+$', resp.headers.get("RateLimit", ""))
        if not re.fullmatch(r'"football";q=7500;w=86400', resp.headers.get("RateLimit-Policy", "")) \
                or not remaining or int(remaining.group(1)) < TR_MIN_REMAINING:
            return {}
        doc = resp.json()
    except Exception:
        return {}
    finals = {}
    for event in doc.get("results", []) if isinstance(doc, dict) else []:
        try:
            score = [event.get("home_score"), event.get("away_score")]
            if (str(event.get("status", "")).upper() in ("FINISHED", "FINAL", "FT")
                    and not event.get("replaced_by")
                    and all(type(x) is int and 0 <= x <= 100 for x in score)):
                # Rows are keyed by fixture UUID, not the numeric event id.
                uid = fixture_uid(event["id"])
                finals[uid] = dict(id=uid, league="tr.1",
                    home=event.get("home_team"), away=event.get("away_team"),
                    kickoff=event.get("event_date"), score=score, source="BZZOIRO_FINAL")
        except (KeyError, TypeError, ValueError):
            continue
    return finals


def settle_tr(rows, now, token):
    """Settle pending tr.1 rows from the licensed finals above.

    At most the two most recent eligible days per run. result() keeps the
    exact-identity checks (id/league/teams/kickoff), the locked-before-
    kickoff rule and the 3-hour posting window; anything uncertain stays
    pending.
    """
    pending = [r for r in rows if r.get("league") == "tr.1" and "result" not in r
               and r.get("day") and instant(r["kickoff"]) + timedelta(hours=3) <= now
               and (now - instant(r["kickoff"])).days <= 14]
    settled = 0
    for day in sorted({r["day"] for r in pending})[-2:]:
        finals = tr_finals(day, token)
        if not finals:
            continue
        for row in pending:
            if row["day"] == day:
                verdict = result(row, finals.get(str(row["id"])), now)
                if verdict:
                    row["result"] = verdict
                    settled += 1
    return settled


def track(s3):
    now=datetime.now(IST)
    today=now.date()
    day=str(today)
    keys=s3.list_objects_v2(Bucket=BUCKET,Prefix=REPORT,MaxKeys=1).get("Contents",[])
    previous=read(s3,keys[0]["Key"]) if keys else {"rows":{},"coupons":{}}
    start=str(today-timedelta(days=89))
    rows={k:v for k,v in previous["rows"].items() if v["day"]>=start}
    coupons={k:v for k,v in previous["coupons"].items() if k>=start}
    for i in range(3):
        d=str(today-timedelta(days=i))
        if d not in coupons:
            try:
                coupons[d]=read(s3,ROOT+"telegram/"+d+".json.gz")
            except s3.exceptions.NoSuchKey:
                pass
    finals={}
    failures=0
    pending=[p for slip in coupons.values() for p in slip]+list(rows.values())
    # V110: technical coupon legs settle from corners/cards/half-corners, so
    # their finals are fetched with technical=1 (DETAIL pulls them asynchronously;
    # a leg whose total is not cached yet stays pending and settles on a later run).
    tech_uids={p["id"] for p in pending if p.get("primary",{}).get("market") in TECH_MARKETS}
    for p in pending:
        t=instant(p["kickoff"])
        if ("result" in p or t+timedelta(hours=3)>now or (today-t.date()).days>14 or p["league"]=="tr.1"):
            continue
        uid=p["id"]
        if uid not in finals:
            if len(finals)>=120 or not ID.fullmatch(uid) or not re.fullmatch(r"[a-z0-9.]+",p["league"]):
                continue
            if failures>=2:
                continue
            try:
                url=f"local-archive/{uid}/coupon-final?day={p['day']}&league={p['league']}"
                if uid in tech_uids:
                    url+="&technical=1"
                finals[uid]=get(url)
            except Exception:
                # An unavailable final must not block new prematch decisions.
                failures+=1
                finals[uid]={}
        verdict=result(p,finals[uid],now)
        if verdict:
            p["result"]=verdict
    fixtures=get("fixtures/daily?day="+day)["matches"]
    local=calendar_finals(fixtures,day)
    for p in pending:
        if p["league"]=="tr.1" and p["day"]==day and "result" not in p:
            verdict=result(p,local.get(p["id"]),now)
            if verdict:
                p["result"]=verdict
    # tr.1 rows from previous days settle from the licensed Bzzoiro source
    # (account-holder approval, issue #201); same-day rows above stay on the
    # display-calendar path.
    settled_tr=settle_tr(pending,now,os.getenv("BZZOIRO_API_KEY",""))
    models=get("coupon-models?day="+day)
    if models["state"]!="READY":
        raise ValueError("model state")
    now=datetime.now(IST)
    if now.date()!=today:
        raise ValueError("date changed")
    capture(rows,fixtures,models["items"],now)
    report=summary(rows,coupons,today)
    # Inverted timestamp makes the first lexicographical key the latest snapshot.
    key=REPORT+str(9999999999999-int(now.timestamp()*1000))+".json.gz"
    create(s3,key,dict(schema=1,at=now.isoformat(),rows=rows,coupons=coupons,summary=report))
    print("V107_VERIFIED",day,report["1"]["overall"],"coupons",len(coupons),"unavailable",failures,"tr_settled",settled_tr)


if __name__=="__main__":
    from contextlib import closing
    with closing(client()) as s3:
        if sys.argv[1:]==["track"]:
            track(s3)
        elif sys.argv[1:]==["analyses"]:
            analyses(s3)
        elif sys.argv[1:]==["coupon"]:
            doc=json.load(sys.stdin)
            create(s3,ROOT+"telegram/"+doc["day"]+".json.gz",coupon(doc))
            print("V107_COUPON_VERIFIED")
        else:
            raise ValueError("mode")
