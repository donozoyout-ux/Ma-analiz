"""Deterministic, offline source-reported model. No external AI.
League-specific Elo; same-day batches prevent unknown kickoff ordering leakage.
Strict replay admits only explicit regulation evidence observed before the day.
"""
from collections import defaultdict, deque
from itertools import groupby
from math import exp, log, factorial
from datetime import date
import json
from app.jobs.v511_inventory import norm,pair
from app.jobs.v517_evidence import aware
from app.jobs.v516_readiness import cutoff_at

def token(row,side):
    return (row["league"],*json.loads(row[side+"_identity"]))

def expected(a,b):
    return 1/(1+10**((b-a-60)/400))

def poisson(a,b):
    # Renormalized finite grid; omitted tail is tiny at capped lambdas.
    a,b=max(.05,min(6,a)),max(.05,min(6,b))
    pa=[exp(-a)*a**i/factorial(i) for i in range(21)]
    pb=[exp(-b)*b**i/factorial(i) for i in range(21)]
    grid=[(i,j,x*y) for i,x in enumerate(pa) for j,y in enumerate(pb)]
    z=sum(p for _,_,p in grid)
    return {"home_goals":round(a,3),"away_goals":round(b,3),
            "probabilities":[sum(p for i,j,p in grid if i>j)/z,sum(p for i,j,p in grid if i==j)/z,sum(p for i,j,p in grid if i<j)/z],
            "over_2_5":sum(p for i,j,p in grid if i+j>=3)/z,
            "btts":sum(p for i,j,p in grid if i>0 and j>0)/z}

def eligible_at(row,day):
    # Cannot infer availability from match date or missing timestamps.
    cutoff=cutoff_at(date.fromisoformat(day))
    score=pair([row["home_score"],row["away_score"]])
    for p in json.loads(row.get("field_evidence_json") or "{}").get("score",[]):
        stamp=aware(p.get("observed_at"))
        if p.get("regulation_verified") is True and stamp is not None and stamp<cutoff and pair(p.get("values"))==score:
            return True
    return False

class Replay:
    def __init__(self):
        self.rating=defaultdict(lambda:1500.)
        self.history=defaultdict(lambda:deque(maxlen=20))
        self.count=defaultdict(int)
        self.names={}
    def model(self,h,a):
        if min(len(self.history[h]),len(self.history[a]))<5:return None
        def avg(k,i):return sum(x[i] for x in self.history[k])/len(self.history[k])
        return poisson((avg(h,0)+avg(a,1))/2,(avg(a,0)+avg(h,1))/2)
    def apply_day(self,rows):
        delta=defaultdict(float)
        for row in rows:
            h,a=token(row,"home"),token(row,"away")
            x,y=row["home_score"],row["away_score"]
            actual=1 if x>y else .5 if x==y else 0
            d=20*(actual-expected(self.rating[h],self.rating[a]))
            delta[h]+=d;delta[a]-=d
            for k,side,own,opp in ((h,"home",x,y),(a,"away",y,x)):
                self.history[k].append((own,opp));self.count[k]+=1;self.names[k]=row[side+"_team"]
        for k,d in delta.items():self.rating[k]+=d
    def rank(self,league):
        return [{"team":self.names[k],"identity":list(k[1:]),"elo":round(self.rating[k],1),"matches":self.count[k]}
                for k in sorted((k for k in self.count if k[0]==league and self.count[k]>=5),key=lambda k:(-self.rating[k],str(k)))]
    def team(self,k):
        if self.count.get(k,0)<5:return None
        return {"elo":round(self.rating[k],1),"matches":self.count[k],
                "power":round(100/(1+10**((1500-self.rating[k])/400)),1)}

def replay(rows,cutoff,strict=False):
    model=Replay();loss=0.;brier=0.;n=0;trained=0
    pending=[]
    # Strict mode delays training until evidence was available before the
    # evaluation day. Descriptive mode is date-only, not as-of proof.
    for day,group in groupby(sorted((r for r in rows if r["date"]<cutoff),key=lambda r:r["date"]),key=lambda r:r["date"]):
        group=list(group)
        if strict:
            available=[r for r in pending if eligible_at(r,day)]
            pending=[r for r in pending if not eligible_at(r,day)]
            for _,batch in groupby(available,key=lambda r:r["date"]):
                batch=list(batch);model.apply_day(batch);trained+=len(batch)
        for r in group:
            if strict and not eligible_at(r,cutoff):continue
            p=model.model(token(r,"home"),token(r,"away"))
            if p:
                x,y=r["home_score"],r["away_score"];actual=0 if x>y else 1 if x==y else 2
                probs=p["probabilities"];loss-=log(max(1e-15,probs[actual]));brier+=sum((v-(i==actual))**2 for i,v in enumerate(probs));n+=1
        if strict:pending.extend(r for r in group if eligible_at(r,cutoff))
        else:model.apply_day(group);trained+=len(group)
    if strict:
        available=[r for r in pending if eligible_at(r,cutoff)]
        for _,batch in groupby(available,key=lambda r:r["date"]):
            batch=list(batch);model.apply_day(batch);trained+=len(batch)
    return model,{"mode":"AS_OF_EVIDENCE" if strict else "DATE_ONLY_EXPLORATORY",
                  "evaluated":n,"trained":trained,"log_loss":loss/n if n else None,"brier":brier/n if n else None,
                  "publishable":False}

def comment(teams,size):
    claims=[]
    for team in teams:
        w=team["windows"][str(size)]
        if w["matches"]==size:
            claims.append({"evidence_id":team["team"]+":form","text":f'{team["team"]}: son {size} maçta atılan gol ortalaması {w["goals_for"]:.2f}, yenilen {w["goals_against"]:.2f}.'})
        else:claims.append({"evidence_id":team["team"]+":missing","text":f'{team["team"]}: {size} maçlık form örneklemi eksik ({w["matches"]}/{size}).'})
        for field,label in (("corners_for","korner"),("first_half_corners_for","ilk yarı korner"),("yellow_cards","sarı kart"),("red_cards","kırmızı kart")):
            v=team["technical"]["windows"][str(size)]["metrics"].get(field)
            if v is not None:claims.append({"evidence_id":team["team"]+":"+field,"text":f'{team["team"]}: {label} ortalaması {v["average"]:.2f} ({v["matches"]}/{size} maç).'})
    comparisons=[]
    a,b=teams
    aw,bw=[t["windows"][str(size)] for t in teams]
    def compare(key,label,x,y,lower=False):
        gap=abs(x-y)
        if gap<.15:text=f"{label}: iki takımın ortalamaları birbirine yakın."
        else:
            winner=a["team"] if (x<y if lower else x>y) else b["team"]
            text=f"{label}: {winner} önde; ortalama fark {gap:.2f}. Bu yalnız geçmiş örneklemi açıklar."
        comparisons.append({"evidence_id":"comparison:"+key,"text":text})
    if aw["matches"]==bw["matches"]==size:
        compare("attack","Hücum",aw["goals_for"],bw["goals_for"])
        compare("defence","Savunma (daha az gol yeme)",aw["goals_against"],bw["goals_against"],True)
        compare("form","Form (maç başına puan)",aw["points_per_match"],bw["points_per_match"])
    for key,label in (("corners_for","Korner üretimi"),("yellow_cards","Sarı kart sıklığı"),("first_half_corners_for","İlk yarı korner")):
        x,y=[t["technical"]["windows"][str(size)]["metrics"].get(key) for t in teams]
        if x and y and x["matches"]==y["matches"]==size:compare(key,label,x["average"],y["average"])
        else:comparisons.append({"evidence_id":"comparison:"+key,"text":label+": tam ve eşit örneklem yok; üstünlük çıkarılmadı."})
    return {"model":"MA-ANALİZ Yerel Bot","sections":{"comparison":comparisons,"statistics":claims}}
