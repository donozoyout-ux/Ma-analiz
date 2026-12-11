"""Offline chronological calibration and connected cross-league evidence.
No credentials or network. Date-only results are exploratory, not certified.
"""
from collections import defaultdict,deque,Counter
from itertools import groupby
from math import exp,log,factorial
from app.analysis.local_rating import Replay,token,poisson
from app.jobs.v511_inventory import pair
import json

def binary(p,y):
    return -log(max(1e-15,p if y else 1-p)),(p-y)**2,int((p>=.5)==bool(y))

class Scores:
    def __init__(self):self.data=defaultdict(lambda:[0,0.,0.,0])
    def add(self,key,p,y):
        if isinstance(p,list):
            loss=-log(max(1e-15,p[y]));brier=sum((v-(i==y))**2 for i,v in enumerate(p));hit=int(max(range(len(p)),key=lambda i:p[i])==y)
        else:loss,brier,hit=binary(p,y)
        d=self.data[key];d[0]+=1;d[1]+=loss;d[2]+=brier;d[3]+=hit
    def report(self):
        return {k:{"matches":n,"log_loss":round(l/n,6),"brier":round(b/n,6),"accuracy":round(h/n,6)} for k,(n,l,b,h) in sorted(self.data.items()) if n}

def total_over(mean,line):
    mean=max(0,min(40,mean))
    return max(0,min(1,1-sum(exp(-mean)*mean**i/factorial(i) for i in range(line+1))))

def calibration(rows,cutoff):
    ordered=sorted((r for r in rows if r["date"]<cutoff and not r["league"].startswith("uefa.")),key=lambda r:(r["date"],str(token(r,"home")),str(token(r,"away"))))
    days=sorted({r["date"] for r in ordered})
    if len(days)<3:return {"status":"INSUFFICIENT_DAYS","factor":1.,"markets":{},"baseline":{}}
    boundary=days[max(1,int(len(days)*.8))]
    model=Replay();technical=defaultdict(lambda:deque(maxlen=20));train=Scores();test=Scores();baseline=Scores();freq=Counter();total=0
    factors=(.8,.9,1.,1.1,1.2);chosen=1.;frozen=False
    for day,group in groupby(ordered,key=lambda r:r["date"]):
        group=list(group)
        if day>=boundary and not frozen:
            table=train.report()
            if table:chosen=min(factors,key=lambda f:table.get(str(f),{}).get("log_loss",float("inf")))
            frozen=True
        for row in group:
            h,a=token(row,"home"),token(row,"away");x,y=row["home_score"],row["away_score"]
            outcome=0 if x>y else 1 if x==y else 2
            pred=model.model(h,a)
            if pred:
                if not frozen:
                    for factor in factors:train.add(str(factor),poisson(pred["home_goals"]*factor,pred["away_goals"]*factor)["probabilities"],outcome)
                else:
                    p=poisson(pred["home_goals"]*chosen,pred["away_goals"]*chosen)
                    test.add("1X2",p["probabilities"],outcome);test.add("OVER_2_5",p["over_2_5"],int(x+y>2));test.add("BTTS",p["btts"],int(x>0 and y>0))
                    baseline.add("1X2",[(freq[i]+1)/(total+3) for i in range(3)],outcome)
                    for key,actual in (("OVER_2_5",int(x+y>2)),("BTTS",int(x>0 and y>0))):baseline.add(key,(freq[key]+1)/(total+2),actual)
            if frozen:
                for field,line in (("corners",9),("yellow_cards",3),("red_cards",0)):
                    value=pair([row.get("home_"+field),row.get("away_"+field)])
                    hs=[v[field] for v in technical[h] if field in v];as_=[v[field] for v in technical[a] if field in v]
                    if value is not None and min(len(hs),len(as_))>=5:
                        mean=(sum(hs)/len(hs)+sum(as_)/len(as_))/2
                        test.add(field.upper()+"_OVER_"+str(line)+".5",total_over(mean,line),int(sum(value)>line))
        for row in group:
            x,y=row["home_score"],row["away_score"];freq[0 if x>y else 1 if x==y else 2]+=1;freq["OVER_2_5"]+=int(x+y>2);freq["BTTS"]+=int(x>0 and y>0);total+=1
            v={f:sum(p) for f in ("corners","yellow_cards","red_cards") if (p:=pair([row.get("home_"+f),row.get("away_"+f)])) is not None}
            for side in ("home","away"):technical[token(row,side)].append(v)
        model.apply_day(group)
    return {"status":"DATE_ONLY_EXPLORATORY","factor":chosen,"holdout_start":boundary,"training_candidates":train.report(),"markets":test.report(),"baseline":baseline.report(),"publishable":False}

def bridge(rows,cutoff,minimum=10):
    """Only explicit shared provider IDs; no name inference or fabricated offsets.
    Pairwise interleague evidence, no global extrapolation from disconnected leagues.
    """
    domestic=defaultdict(set);edges=defaultdict(lambda:[0,0.])
    ordered=sorted((r for r in rows if r["date"]<cutoff),key=lambda r:r["date"])
    for _,batch in groupby(ordered,key=lambda r:r["date"]):
        batch=list(batch)
        for r in batch:
            if not r["league"].startswith("uefa."):continue
            ids=[json.loads(r[s+"_identity"]) for s in ("home","away")]
            if any(x[0]!="bzzoiro" for x in ids):continue
            leagues=[domestic[x[1]] for x in ids]
            if any(len(x)!=1 for x in leagues):continue
            a,b=[next(iter(x)) for x in leagues]
            if a==b:continue
            x,y=r["home_score"],r["away_score"];v=1 if x>y else .5 if x==y else 0
            key=tuple(sorted((a,b)));e=edges[key];e[0]+=1;e[1]+=v if a==key[0] else 1-v
        for r in batch:
            if r["league"].startswith("uefa."):continue
            for s in ("home","away"):
                k=json.loads(r[s+"_identity"])
                if k[0]=="bzzoiro":domestic[k[1]].add(r["league"])
    return {"status":"EXPLORATORY_PAIRWISE" if any(n>=minimum for n,_ in edges.values()) else "INSUFFICIENT_CROSS_LEAGUE_EVIDENCE","minimum":minimum,
            "pairs":[{"leagues":list(k),"matches":n,"first_league_result_share":round(v/n,4) if n>=minimum else None} for k,(n,v) in sorted(edges.items())],"global_elo_available":False}
