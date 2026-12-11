"""Date-only walk-forward experiment. No production or network access.
Candidates frozen before holdout; scores use identical eligible rows per market.
"""
from collections import Counter,defaultdict,deque
from itertools import groupby
from math import exp,log
from datetime import date
from app.analysis.local_rating import Replay,token
from app.analysis.local_calibration import Scores,total_over
from app.jobs.v511_inventory import pair

MARKETS={"corners":9,"yellow_cards":3,"red_cards":0}
GOALS=("1X2","OVER_2_5","BTTS")
GOAL_MODELS=("FREQUENCY","POISSON","ELO_POISSON","RECENCY","OPPONENT_ADJUSTED","VENUE","COMBINED","DIXON_COLES")
TECH_MODELS=("FREQUENCY","POISSON","NEG_BINOM","NEG_BINOM_RECENCY")
MIN_TEST=100

def distribution(a,b,rho=0.):
    a,b=max(.05,min(6.,a)),max(.05,min(6.,b))
    # The truncated Poisson grid factorizes. A prefix sum gives the win
    # marginals, then Dixon-Coles only changes four low-score cells.
    pa=[exp(-a)];pb=[exp(-b)]
    for i in range(1,21):
        pa.append(pa[-1]*a/i);pb.append(pb[-1]*b/i)
    # Dixon-Coles correction only to four low-score cells, with safe rho.
    rho=max(-.95/max(a,b),min(.95/max(1.,a*b),rho))
    home_win = away_win = home_below = away_below = draw = 0.
    for home, away in zip(pa, pb):
        home_win += home * away_below
        away_win += away * home_below
        draw += home * away
        home_below += home
        away_below += away
    change_00 = -pa[0] * pb[0] * a * b * rho
    change_01 = pa[0] * pb[1] * a * rho
    change_10 = pa[1] * pb[0] * b * rho
    change_11 = -pa[1] * pb[1] * rho
    probs = [home_win + change_10, draw + change_00 + change_11, away_win + change_01]
    z=sum(probs)
    over = home_below * away_below - sum(pa[i] * pb[j] for i in range(3) for j in range(3 - i))
    both = (home_below - pa[0]) * (away_below - pb[0]) + change_11
    return {"1X2":[p/z for p in probs],"OVER_2_5":over/z,"BTTS":both/z}

def nb_over(mean,variance,line):
    mean=max(0.,min(40.,mean))
    if mean==0:return 0.
    if variance<=mean+1e-6:return total_over(mean,line)
    shape=max(.05,mean*mean/(variance-mean))
    p=shape/(shape+mean);mass=exp(shape*log(p));cdf=mass
    for k in range(1,line+1):
        mass*=((shape+k-1)/k)*(1-p);cdf+=mass
    return max(0.,min(1.,1-cdf))

def weighted(items,day,recency=False):
    # rows: (date, goals for, against, home, opponent pre-match Elo)
    w=[exp(-log(2)*max(0,(day-x[0]).days)/120) if recency else 1. for x in items]
    return [sum(v*x[i] for v,x in zip(w,items))/sum(w) for i in (1,2)]

def lambdas(history,ratings,h,a,day):
    hs,as_=list(history[h]),list(history[a])
    if min(len(hs),len(as_))<5:return None
    def base(x,y):return ((x[0]+y[1])/2,(y[0]+x[1])/2)
    raw=base(weighted(hs,day),weighted(as_,day))
    recent=base(weighted(hs,day,True),weighted(as_,day,True))
    # Fixed moderate Elo coefficient, no tuning on test outcomes.
    ratio=exp(max(-.45,min(.45,(ratings[h]-ratings[a]+60)/800)))
    def elo(x):return x[0]*ratio,x[1]/ratio
    def adjusted(items):
        # Stronger opponents increase credited attack, reduce credited conceded goals.
        fixed=[(d,g*exp(max(-.35,min(.35,(opp-1500)/1000))),c*exp(max(-.35,min(.35,(1500-opp)/1000))),v,opp) for d,g,c,v,opp in items]
        return weighted(fixed,day,True)
    opp=base(adjusted(hs),adjusted(as_))
    home=[x for x in hs if x[3]];away=[x for x in as_ if not x[3]]
    # Common sample: venue falls back to overall with explicit shrinkage.
    def shrink(items,all_):
        prior=weighted(all_,day,True)
        if not items:return prior
        sample=weighted(items,day,True);n=len(items)
        return [(n*x+5*y)/(n+5) for x,y in zip(sample,prior)]
    venue=base(shrink(home,hs),shrink(away,as_))
    combined=elo(tuple((x+y)/2 for x,y in zip(opp,venue)))
    return {"POISSON":(*raw,0.),"ELO_POISSON":(*elo(raw),0.),"RECENCY":(*recent,0.),
            "OPPONENT_ADJUSTED":(*opp,0.),"VENUE":(*venue,0.),"COMBINED":(*combined,0.),"DIXON_COLES":(*combined,-.08)}

def technical_candidates(hs,as_,line,day):
    if min(len(hs),len(as_))<5:return None
    # Equal team contribution; actual totals include both teams.
    def moments(recency):
        values=[]
        for sample in (hs,as_):
            w=[exp(-log(2)*max(0,(day-d).days)/120) if recency else 1. for d,_ in sample]
            mean=sum(v*x for v,(_,x) in zip(w,sample))/sum(w)
            second=sum(v*x*x for v,(_,x) in zip(w,sample))/sum(w)
            values.append((mean,second))
        m=sum(x[0] for x in values)/2
        return m,max(0.,sum(x[1] for x in values)/2-m*m)
    m,v=moments(False);rm,rv=moments(True)
    return {"POISSON":total_over(m,line),"NEG_BINOM":nb_over(m,v,line),"NEG_BINOM_RECENCY":nb_over(rm,rv,line)}

def tournament(rows,cutoff):
    ordered=sorted((r for r in rows if r["date"]<cutoff and not r["league"].startswith("uefa.")),key=lambda r:(r["date"],str(token(r,"home")),str(token(r,"away"))))
    days=sorted({r["date"] for r in ordered})
    if len(days)<10:return {"status":"INSUFFICIENT_DAYS","markets":{},"publishable":False}
    train_end=days[int(len(days)*.6)];test_start=days[int(len(days)*.8)]
    model=Replay();history=defaultdict(lambda:deque(maxlen=20))
    tech=defaultdict(lambda:deque(maxlen=20));freq=defaultdict(Counter)
    validation=defaultdict(Scores);holdout=defaultdict(Scores)
    for day,group in groupby(ordered,key=lambda r:r["date"]):
        group=list(group);d=date.fromisoformat(day)
        bucket=holdout if day>=test_start else validation if day>=train_end else None
        if bucket is not None:
            for r in group:
                h,a=token(r,"home"),token(r,"away");x,y=r["home_score"],r["away_score"];lg=r["league"]
                target={"1X2":0 if x>y else 1 if x==y else 2,"OVER_2_5":int(x+y>2),"BTTS":int(x>0 and y>0)}
                params=lambdas(history,model.rating,h,a,d)
                if params:
                    for candidate,args in params.items():
                        pred=distribution(*args)
                        for market in GOALS:bucket[market].add(candidate,pred[market],target[market])
                    for market in GOALS:
                        c=freq[lg,market];n=sum(c.values())
                        p=[(c[i]+1)/(n+3) for i in range(3)] if market=="1X2" else (c[1]+1)/(n+2)
                        bucket[market].add("FREQUENCY",p,target[market])
                for field,line in MARKETS.items():
                    value=pair([r.get("home_"+field),r.get("away_"+field)])
                    if value is None:continue
                    pred=technical_candidates(tech[h,field],tech[a,field],line,d)
                    if pred is None:continue
                    market=field.upper()+"_OVER_"+str(line)+".5";y_=int(sum(value)>line)
                    c=freq[lg,market];pred["FREQUENCY"]=(c[1]+1)/(sum(c.values())+2)
                    for candidate,p in pred.items():bucket[market].add(candidate,p,y_)
        for r in group:
            h,a=token(r,"home"),token(r,"away");x,y=r["home_score"],r["away_score"];lg=r["league"]
            for k,opp,g,c,home in ((h,a,x,y,True),(a,h,y,x,False)):
                history[k].append((d,g,c,home,model.rating[opp]))
            for market,value in (("1X2",0 if x>y else 1 if x==y else 2),("OVER_2_5",int(x+y>2)),("BTTS",int(x>0 and y>0))):freq[lg,market][value]+=1
            for field,line in MARKETS.items():
                value=pair([r.get("home_"+field),r.get("away_"+field)])
                if value is not None:
                    for k in (h,a):tech[k,field].append((d,sum(value)))
                    freq[lg,field.upper()+"_OVER_"+str(line)+".5"][int(sum(value)>line)]+=1
        model.apply_day(group)
    markets={}
    for market in sorted(set(validation)|set(holdout)):
        val=validation[market].report();test=holdout[market].report()
        selected=min(val,key=lambda k:(val[k]["log_loss"],k)) if val else None
        # Holdout is a gate, never used to choose a replacement candidate.
        chosen=test.get(selected,{})
        base=test.get("FREQUENCY",{})
        equal=len({v["matches"] for v in test.values()})<=1 and len({v["matches"] for v in val.values()})<=1
        passed=bool(equal and selected and chosen.get("matches",0)>=MIN_TEST and base and chosen["log_loss"]<base["log_loss"] and chosen["brier"]<=base["brier"])
        markets[market]={"validation_selected":selected,"validation":val,"holdout":test,"equal_samples":equal,
                         "decision":"EXPERIMENTAL_CANDIDATE" if passed else "BASELINE_OR_INSUFFICIENT",
                         "selected_for_preview":selected if passed else "FREQUENCY" if base else None}
    return {"status":"DATE_ONLY_EXPLORATORY","validation_start":train_end,"holdout_start":test_start,
            "markets":markets,"publishable":False,"strict_as_of":False,"note":"Candidate selection on validation only; holdout gate; no production promotion."}
