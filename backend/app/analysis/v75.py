"""Chronological replay and append-only pre-kickoff decisions. No network."""
from collections import defaultdict, deque
from datetime import date, timedelta
from hashlib import sha256
from itertools import groupby
import json
from math import isfinite, log, exp

from app.analysis.local_model_selection import lambdas, distribution
from app.analysis.local_rating import Replay
from app.analysis.prediction import make_prediction
from app.analysis.coupons import build_coupon
from app.storage.r2_daily import IST, canonical, instant

FIELDS = {"1x2": ("home_win", "draw", "away_win"),
          "o25": ("under_25_goals", "over_25_goals"), "btts": ("btts_no", "btts_yes")}


def digest(doc):
    return sha256(canonical(doc)).hexdigest()


def actual(score):
    x, y = score
    return {"1x2": 0 if x > y else 2 if y > x else 1,
            "o25": int(x+y >= 3), "btts": int(min(x, y) > 0)}


def bucket(key, p):
    return f"{key}/{min(9,int(p*10))}"


def adjusted(p, params):
    p = min(1-1e-10, max(1e-10, p))
    logit = params[0] + params[1]*log(p/(1-p))
    return 1/(1+exp(-max(-25, min(25, logit))))


def fit(samples):
    """Regularized Platt scaling for the probability of the leading class."""
    a,b = 0.,1.
    for _ in range(25):
        g,h = 10*a,10*(b-1)
        aa,ab,bb = 10.,0.,10.
        for p,y in samples:
            x = log(p/(1-p))
            q = adjusted(p,(a,b))
            w = q*(1-q)
            g += q-y
            h += x*(q-y)
            aa += w
            ab += w*x
            bb += w*x*x
        det = aa*bb-ab*ab
        a -= (bb*g-ab*h)/det
        b -= (aa*h-ab*g)/det
        if abs(g)+abs(h)<1e-7:
            break
    return [a,b]


def metrics(samples, params):
    if not samples:
        return dict(n=0)
    def loss(p,y):
        return -log(p if y else 1-p)
    pairs=[(p,adjusted(p,params),y) for p,y in samples]
    n=len(pairs)
    return dict(n=n,raw=sum((p-y)**2 for p,q,y in pairs)/n,
                calibrated=sum((q-y)**2 for p,q,y in pairs)/n,
                raw_log=sum(loss(p,y) for p,q,y in pairs)/n,
                calibrated_log=sum(loss(q,y) for p,q,y in pairs)/n)


def passes(s):
    return (s.get("n",0)>=100 and s["calibrated"]<s["raw"]
            and s["calibrated_log"]<=s["raw_log"])


def validate_market(train, validation, test):
    params=fit(train)
    val=metrics(validation,params)
    holdout=metrics(test,params)
    return dict(**holdout,validation=val,params=params,training=len(train),
                accepted=len(train)>=300 and params[1]>0 and passes(val) and passes(holdout))


def calibrate(archive, now):
    # Historical backfill is retrospective only. No target-day score enters features.
    data = []
    seen = set()
    for i in range(len(archive.parts)):
        for r in archive.partition(i):
            if r["provider_match_id"] in seen:
                raise ValueError("DUPLICATE_MATCH")
            seen.add(r["provider_match_id"])
            day = r["kickoff_utc"].astimezone(IST).date()
            if (day >= now.astimezone(IST).date() or r["status"] != "FINISHED" or
                    not r["observed_at"] or not r["kickoff_utc"] < r["observed_at"] <= now):
                continue
            data.append((day, str(r["provider_match_id"]), r["league"],
                         str(r["home_provider_team_id"]), str(r["away_provider_team_id"]),
                         r["home_score"], r["away_score"]))
    data.sort()
    if len(data)<3:
        raise ValueError("INSUFFICIENT_ARCHIVE")
    validation = data[int(len(data)*.6)][0]
    split = data[int(len(data)*.8)][0]
    if not data[0][0]<validation<split:
        raise ValueError("INSUFFICIENT_DAYS")
    replay = Replay()
    history = defaultdict(lambda: deque(maxlen=20))
    bins = defaultdict(lambda: [0, 0])
    checks = defaultdict(list)
    for day, rows in groupby(data, key=lambda r: r[0]):
        batch = []
        for _, _, league, h, a, x, y in rows:
            home, away = (league,h), (league,a)
            params = lambdas(history, replay.rating, home, away, day)
            if params:
                out = distribution(*params["ELO_POISSON"])
                for key, values in (("1x2", out["1X2"]), ("o25",[1-out["OVER_2_5"],out["OVER_2_5"]]),
                                    ("btts",[1-out["BTTS"],out["BTTS"]])):
                    p = max(values)
                    win = int(values.index(p) == actual((x,y))[key])
                    b = bucket(key,p)
                    if day < validation:
                        bins[b][0] += win
                        bins[b][1] += 1
                    fold = 0 if day < validation else 1 if day < split else 2
                    if 0<p<1 and (fold==0 or bins[b][1]>=30):
                        checks[key,fold].append((p,win))
            batch.append(dict(league=league,home_identity=json.dumps([h]),away_identity=json.dumps([a]),
                              home_team=h,away_team=a,home_score=x,away_score=y))
        for r in batch:
            h,a = [(r["league"],r[s+"_team"]) for s in ("home","away")]
            x,y = r["home_score"],r["away_score"]
            history[h].append((day,x,y,True,replay.rating[a]))
            history[a].append((day,y,x,False,replay.rating[h]))
        replay.apply_day(batch)
    scores={k:validate_market(*(checks[k,i] for i in range(3))) for k in FIELDS}
    return dict(method="platt-v2",validation_start=str(validation),
                archive=archive.pin,as_of=now.isoformat(),split=str(split),matches=len(data),
                retrospective=True,bins=dict(bins),scores=scores)


def choose(row, analysis, cal, now):
    start = instant(row["kickoff_time"])
    if (not analysis or analysis.get("publishable") is not False or analysis["match_id"] != row["id"] or instant(analysis["kickoff"]) != start
            or not instant(analysis["created_at"]) <= now < start or instant(cal["as_of"]) > now
            or row["status"] not in ("SCHEDULED","NOT_STARTED") or row.get("score") is not None
            or row.get("schedule_conflict") or instant(row["source_observed_at"]) > now):
        return None
    picks = {}
    for card in analysis["cards"]:
        k,v = card["key"],card.get("values")
        score = cal["scores"].get(k)
        if (k not in FIELDS or not score or score["n"] < 100
                or not v or len(v)!=len(FIELDS[k]) or not all(isfinite(p) and 0<=p<=1 for p in v)
                or abs(sum(v)-1)>1e-6 or min(card["samples"])<5):
            continue
        p=max(v)
        _,n=cal["bins"].get(bucket(k,p),(0,0))
        if n<30:
            continue
        if (cal.get("method")!="platt-v2" or not score.get("accepted")
                or not passes(score) or not passes(score["validation"])
                or score["training"]<300 or score["params"][1]<=0):
            continue
        probability=adjusted(p,score["params"])
        picks[k]=dict(key=k,index=v.index(p),raw=p,p=probability,n=n,holdout_improved=True)
    if picks:
        return dict(day=row["date"],kickoff=row["kickoff_time"],created_at=now.isoformat(),
                    calibration=digest(cal),analysis=digest(analysis),publishable=False,
                    picks=sorted(picks.values(),key=lambda p:(-p["p"],p["key"]))[:3])


def outcome(mid, record, row, state, now):
    if not row:
        return "pending"
    if row["status"] in {"CANCELLED","CANCELED","REPLACED"} or row["kickoff_time"]!=record["kickoff"]:
        return "void"
    o=state.get("outcomes",{}).get(mid)
    if (not o or mid not in state["settlements"] or not o.get("regulation_verified")
            or row["status"]!="FINISHED" or o["match_id"]!=mid or row["score"]!=o["score"]
            or not instant(record["created_at"]) < instant(record["kickoff"]) < instant(o["observed_at"]) <= now
            or len({r["source"].strip().casefold() for r in o["source_receipts"] if r["score"]==o["score"]})<2
            or len({r["sha256"] for r in o["source_receipts"]})!=2):
        return "pending"
    return actual(o["score"])


def cycle(book,state,cal,prices,now):
    rows={r["id"]:r for group in state["days"].values() for r in group}
    records=book.setdefault("records",{})
    coupons=book.setdefault("coupons",{})
    for mid,row in rows.items():
        if mid not in records:
            frozen=choose(row,state.get("analyses",{}).get(mid),cal,now)
            if frozen:
                records[mid]=frozen
    offers=defaultdict(list)
    for mid,r in records.items():
        result=outcome(mid,r,rows.get(mid),state,now)
        if r.get("results",["pending"])[0]=="pending":
            r["results"]=[result if isinstance(result,str) else "correct" if result[p["key"]]==p["index"]
                          else "wrong" for p in r["picks"]]
        if (mid not in prices or not now<instant(r["kickoff"]) or r["results"][0]!="pending"
                or mid not in rows or rows[mid]["status"] not in ("SCHEDULED","NOT_STARTED") or rows[mid].get("score") is not None):
            continue
        obs=prices[mid][-1]
        if not instant(obs["provider_last_polled_at"])<=instant(obs["observed_at"])<=now:
            continue
        for p in r["picks"]:
            field=FIELDS[p["key"]][p["index"]]
            price=obs["odds"].get(field)
            if price and isfinite(price) and price>1:
                draft=make_prediction(market=p["key"],selection=mid,probability=p["p"],
                    raw_confidence=p["p"],sample_size=p["n"],decimal_odds=price)
                if draft:
                    offers[r["day"]].append((mid,price,draft))
    for day,items in offers.items():
        ticket=build_coupon(items,kind="VALUE")
        if ticket and day not in coupons:
            legs=[]
            for d in ticket.items:
                mid=d.selection
                idx=next(i for i,p in enumerate(records[mid]["picks"]) if p["key"]==d.market)
                legs.append(dict(mid=mid,index=idx,price=next(o for m,o,x in items if x==d),
                                 observation=digest(prices[mid][-1])))
            coupons[day]=dict(legs=legs,total=ticket.total_odds,created_at=now.isoformat())
    for c in coupons.values():
        statuses=[records[l["mid"]]["results"][l["index"]] for l in c["legs"]]
        c["status"]=next((s for s in ("wrong","pending","correct","void") if s in statuses),"void")
    return book


def stats(book,today):
    result={}
    for window in (1,7,30,0):
        statuses=[r["results"][0] for r in book.get("records",{}).values()
                  if 0<=(today-date.fromisoformat(r["day"])).days<(window or 10**6)]
        counts={s:statuses.count(s) for s in ("correct","wrong","pending","void")}
        n=counts["correct"]+counts["wrong"]
        result[str(window)]=dict(**counts,rate=counts["correct"]/n if n else None)
    return result
