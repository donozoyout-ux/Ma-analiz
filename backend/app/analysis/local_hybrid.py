"""Offline hybrid inference with the same feature definitions as the tournament.
No network, AI provider, or production dependencies.
"""
from collections import defaultdict,Counter,deque
from itertools import groupby
from datetime import date
from app.analysis.local_rating import Replay,token
from app.analysis.local_model_selection import lambdas,distribution,technical_candidates,MARKETS,GOALS
from app.jobs.v511_inventory import pair

class HybridState:
    def __init__(self,rows,cutoff):
        self.cutoff=cutoff
        self.model=Replay();self.history=defaultdict(lambda:deque(maxlen=20))
        self.tech=defaultdict(lambda:deque(maxlen=20));self.freq=defaultdict(Counter)
        ordered=sorted((r for r in rows if r["date"]<cutoff and not r["league"].startswith("uefa.")),key=lambda r:(r["date"],str(token(r,"home")),str(token(r,"away"))))
        for day,group in groupby(ordered,key=lambda r:r["date"]):
            group=list(group);d=date.fromisoformat(day)
            for r in group:
                h,a=token(r,"home"),token(r,"away");x,y=r["home_score"],r["away_score"];lg=r["league"]
                for k,opp,g,c,home in ((h,a,x,y,True),(a,h,y,x,False)):
                    self.history[k].append((d,g,c,home,self.model.rating[opp]))
                for market,value in (("1X2",0 if x>y else 1 if x==y else 2),("OVER_2_5",int(x+y>2)),("BTTS",int(x>0 and y>0))):self.freq[lg,market][value]+=1
                for field,line in MARKETS.items():
                    value=pair([r.get("home_"+field),r.get("away_"+field)])
                    if value is not None:
                        for k in (h,a):self.tech[k,field].append((d,sum(value)))
                        self.freq[lg,field.upper()+"_OVER_"+str(line)+".5"][int(sum(value)>line)]+=1
            self.model.apply_day(group)
    def predict(self,h,a,report,day):
        markets={}
        names=[*GOALS,*(f.upper()+"_OVER_"+str(line)+".5" for f,line in MARKETS.items())]
        if day!=self.cutoff:raise ValueError("HYBRID_CUTOFF")
        if not h or not a or h==a or h[0]!=a[0]:
            return {k:{"status":"INCOMPARABLE_LEAGUES_OR_IDENTITY","probabilities":None} for k in names}
        day=date.fromisoformat(day);lg=h[0]
        params=lambdas(self.history,self.model.rating,h,a,day)
        for market in names:
            decision=report.get("markets",{}).get(market,{})
            selected=decision.get("selected_for_preview")
            c=self.freq[lg,market];n=sum(c.values())
            if market in GOALS:
                samples=[len(self.history[h]),len(self.history[a])]
                candidate=distribution(*params[selected])[market] if params and selected in params else None
                base=[(c[i]+1)/(n+3) for i in range(3)] if market=="1X2" else (c[1]+1)/(n+2)
            else:
                field,line=next((f,l) for f,l in MARKETS.items() if market==f.upper()+"_OVER_"+str(l)+".5")
                hs,as_=self.tech[h,field],self.tech[a,field]
                samples=[len(hs),len(as_)]
                pred=technical_candidates(hs,as_,line,day)
                candidate=pred.get(selected) if pred else None
                base=(c[1]+1)/(n+2)
            info={"model":selected,"team_samples":samples,"league_samples":n,"probabilities":None,
                  "uncertainty":"EXPLORATORY_NOT_CALIBRATED_AS_OF","test":decision.get("holdout",{}).get(selected)}
            # Match the tournament's common eligibility; league frequencies are
            # not presented as team predictions for sparse teams.
            if not selected or min(samples)<5 or n<30:
                markets[market]={**info,"status":"INSUFFICIENT_DATA"};continue
            value=base if selected=="FREQUENCY" else candidate
            if value is None:
                markets[market]={**info,"status":"MODEL_UNAVAILABLE"};continue
            probs=value if isinstance(value,list) else [1-value,value]
            markets[market]={**info,"status":"EXPERIMENTAL","probabilities":probs,
                             "labels":["HOME","DRAW","AWAY"] if market=="1X2" else ["NO","YES"],
                             "basis":"LEAGUE_FREQUENCY" if selected=="FREQUENCY" else "TEAM_HISTORY",
                             "uncertainty":"LIMITED_SAMPLE" if min(samples)<10 else "UNVERIFIED_AS_OF"}
        return markets
