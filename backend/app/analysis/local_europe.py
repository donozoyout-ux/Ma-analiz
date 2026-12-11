"""Exploratory connected European Elo from archived cup results.
Exact unique domestic provider identity or reviewed exact alias only.
No invented league offsets; cup predictions use only connected evidence.
"""
from collections import defaultdict,Counter
from itertools import groupby
from app.archive.team_identity import VERIFIED_TEAM_IDS
from app.jobs.v6_final import ALIASES
from app.jobs.v511_inventory import norm,pair
from app.analysis.local_rating import expected
from app.analysis.local_model_selection import distribution
from app.analysis.local_calibration import Scores
from math import exp
import json

TOP={"en.pl","es.1","it.1","de.bl1","fr.1","be.1","tr.1","pt.1","nl.1","sco.1"}
CUPS={"uefa.cl","uefa.el","uefa.ecl"}
MIN_EDGE=10
MIN_CLUB=5

class Europe:
    def __init__(self,rows,cutoff):
        self.ratings=defaultdict(lambda:1500.)
        self.count=Counter();self.cup_count=Counter();self.edges=Counter()
        self.names={};self.name_index=defaultdict(set);self.domestic=defaultdict(set)
        self.issues=Counter();self.matched=0;self.cup_rows=0
        self.samples=[];self.cup_totals=Counter();self.goal_sum=0
        self.league_ratings=defaultdict(lambda: 1500.)
        self.league_matches=Counter()
        self.sparse_samples=[]
        ordered=sorted((r for r in rows if r["date"]<cutoff and r["league"] in TOP|CUPS),key=lambda r:(r["date"],r["league"],r["home_team"],r["away_team"]))
        for _,group in groupby(ordered,key=lambda r:r["date"]):
            batch=list(group);delta=defaultdict(float);cup_updates=[];league_delta=defaultdict(float)
            for row in batch:
                lg=row["league"];cup=lg in CUPS
                if cup:self.cup_rows+=1
                ids=[self.resolve(row,s) for s in ("home","away")]
                if None in ids or ids[0]==ids[1]:
                    if cup:self.issues["UNRESOLVED_OR_AMBIGUOUS"]+=1
                    continue
                h,a=ids
                if cup:
                    if h[0]==a[0]:
                        self.issues["SAME_DOMESTIC_LEAGUE"]+=1;continue
                    diagnostic=self.diagnose((h[0],"bzzoiro",h[1]),(a[0],"bzzoiro",a[1]))
                    cup_size = sum(self.cup_totals.values())
                    if cup_size >= 30:
                        sample = {"date": row["date"], "mean": self.goal_sum / cup_size,
                                  "frequency": dict(self.cup_totals), "score": [row["home_score"], row["away_score"]]}
                        if diagnostic["eligible"]:
                            self.samples.append({**sample, "gap": self.ratings[h] - self.ratings[a]})
                        elif self.league_fallback_ready(h, a, diagnostic):
                            self.sparse_samples.append({**sample, "gap": self.league_gap(h[0], a[0])})
                    x, y = row["home_score"], row["away_score"]
                    result = 1 if x > y else .5 if x == y else 0
                    change = 12 * (result - expected(self.league_ratings[h[0]], self.league_ratings[a[0]]))
                    league_delta[h[0]] += change
                    league_delta[a[0]] -= change
                    cup_updates.append((h,a,row["home_score"],row["away_score"]))
                    self.matched+=1
                x,y=row["home_score"],row["away_score"]
                score=1 if x>y else .5 if x==y else 0
                d=20*(score-expected(self.ratings[h],self.ratings[a]))
                delta[h]+=d;delta[a]-=d
                for side,k in zip(("home","away"),ids):self.names[k]=row[side+"_team"]
            for k,v in delta.items():self.ratings[k]+=v
            for league, change in league_delta.items():
                self.league_ratings[league] += change
            for row in batch:
                ids=[self.resolve(row,s) for s in ("home","away")]
                if None not in ids and ids[0]!=ids[1] and not (row["league"] in CUPS and ids[0][0]==ids[1][0]):self.count.update(ids)
            for h,a,x,y in cup_updates:
                self.edges[tuple(sorted((h[0],a[0])))]+=1
                self.cup_count.update((h,a))
                self.league_matches.update((h[0], a[0]))
                self.cup_totals[0 if x>y else 1 if x==y else 2]+=1
                self.goal_sum+=x+y
            # Identity observations become usable only after their date.
            for row in batch:
                if row["league"] not in TOP:continue
                for side in ("home","away"):
                    ident=json.loads(row[side+"_identity"])
                    if ident[0]!="bzzoiro":continue
                    k=(row["league"],ident[1]);self.domestic[ident[1]].add(k)
                    self.name_index[norm(row[side+"_team"])].add(k)
    def resolve(self,row,side):
        lg=row["league"];name=row[side+"_team"];ident=json.loads(row[side+"_identity"])
        if lg in TOP:
            if ident[0]=="bzzoiro":return (lg,ident[1])
            # Exact reviewed mapping, or previously observed unique exact name.
            known={(l,p) for (l,n),p in VERIFIED_TEAM_IDS.items() if l==lg and n==norm(name)}
            known|={k for k in self.name_index[norm(name)] if k[0]==lg}
            return next(iter(known)) if len(known)==1 else None
        if ident[0]=="bzzoiro":
            candidates=self.domestic[ident[1]]
        else:
            names={norm(name)}
            alias=ALIASES.get(name)
            if alias:names.update(norm(n) for n in alias[1])
            candidates=set()
            for n in names:
                candidates.update(self.name_index[n])
                candidates.update((l,p) for (l,v),p in VERIFIED_TEAM_IDS.items() if l in TOP and v==n and (l,p) in self.domestic[p])
            if alias:candidates={k for k in candidates if k[0]==alias[0]}
        return next(iter(candidates)) if len(candidates)==1 else None
    def connected(self,a,b):
        if a==b:return True
        reached={a}
        while True:
            new=reached|{y for edge,n in self.edges.items() if n>=MIN_EDGE for x,y in (edge,edge[::-1]) if x in reached}
            if new==reached:return b in reached
            reached=new
    def diagnose(self,h,a):
        teams=[];reasons=[]
        for key in (h,a):
            if not key or len(key)!=3 or key[1]!="bzzoiro":
                teams.append({"league":None,"matches":0,"cup_matches":0,"reasons":["IDENTITY_MISSING"]});continue
            k=(key[0],key[2]);issues=[]
            if self.count[k]<20:issues.append("TOTAL_HISTORY_SHORT")
            if self.cup_count[k]<MIN_CLUB:issues.append("CUP_HISTORY_SHORT")
            teams.append({"league":k[0],"matches":self.count[k],"cup_matches":self.cup_count[k],"reasons":issues})
        if any(t["league"] is None for t in teams):reasons.append("IDENTITY_MISSING")
        elif teams[0]["league"]==teams[1]["league"]:reasons.append("SAME_LEAGUE")
        elif not self.connected(teams[0]["league"],teams[1]["league"]):reasons.append("LEAGUE_CONNECTION_SHORT")
        return {"eligible":not reasons and not any(t["reasons"] for t in teams),"teams":teams,"reasons":reasons}
    def compare(self,h,a):
        if not self.diagnose(h,a)["eligible"]:return None
        h=(h[0],h[2]);a=(a[0],a[2])
        return {"home":round(self.ratings[h],1),"away":round(self.ratings[a],1),
                "cup_samples":[self.cup_count[h],self.cup_count[a]],"status":"EXPLORATORY_CONNECTED_ELO","probabilities":None}
    def league_fallback_ready(self, h, a, diagnostic):
        return not diagnostic["eligible"] and not diagnostic["reasons"] and all(
            self.league_matches[key[0]] >= 30 for key in (h, a))

    def league_coefficient(self, league):
        n = self.league_matches[league]
        return max(-150., min(150., (self.league_ratings[league] - 1500.) * n / (n + 50)))

    def league_gap(self, home, away):
        return self.league_coefficient(home) - self.league_coefficient(away)

    def calibrated(self):
        return {**cup_test(self.samples), "league_fallback": cup_test(self.sparse_samples)}

    def predict(self,h,a,report):
        diagnostic = self.diagnose(h, a)
        if diagnostic["reasons"]:
            return {}
        home, away = (h[0], h[2]), (a[0], a[2])
        n = sum(self.cup_totals.values())
        if n < 30:
            return {}
        if diagnostic["eligible"]:
            gap = self.ratings[home] - self.ratings[away]
            basis = "EUROPE_CUP_HISTORY"
        elif self.league_fallback_ready(home, away, diagnostic):
            report = report.get("league_fallback", {})
            gap = self.league_gap(home[0], away[0])
            basis = "EUROPE_LEAGUE_FALLBACK"
        else:
            return {}
        if report.get("decision") != "EXPERIMENTAL_CANDIDATE":
            return {}
        selected = report["selected"]
        return {"1X2": {"status": "EXPERIMENTAL", "model": ("EUROPE" if basis == "EUROPE_CUP_HISTORY" else basis) + "_" + selected,
                        "probabilities": cup_probs(gap, self.goal_sum / n, selected),
                        "labels": ["HOME", "DRAW", "AWAY"],
                        "team_samples": [self.cup_count[home], self.cup_count[away]],
                        "league_samples": n, "basis": basis, "uncertainty": "UNVERIFIED_AS_OF",
                        "test": report["holdout"][selected]}}

    def report(self):
        return {"cup_rows":self.cup_rows,"matched":self.matched,"issues":dict(self.issues),
                "edges":[{"leagues":list(k),"matches":n,"eligible":n>=MIN_EDGE} for k,n in sorted(self.edges.items())],
                "league_strength": {league: {"matches": n, "coefficient": round(self.league_coefficient(league), 1)
                                              if n >= 30 else None}
                                    for league, n in sorted(self.league_matches.items())},
                "minimum_edge":MIN_EDGE,"minimum_club_cup_matches":MIN_CLUB,"publishable":False}

CANDIDATES={"ELO_POISSON":(800.,0.),"ELO_DIXON_COLES":(800.,-.08),"ELO_SHRUNK":(1200.,-.08)}
def cup_probs(gap,mean,name):
    scale,rho=CANDIDATES[name]
    ratio=exp(max(-.8,min(.8,(gap+60)/scale)))
    return distribution(mean*ratio/(1+ratio),mean/(1+ratio),rho)["1X2"]

def cup_test(samples):
    days=sorted({s["date"] for s in samples})
    result={"status":"DATE_ONLY_EXPLORATORY","eligible_samples":len(samples),"validation":{},"holdout":{},"selected":None,
            "decision":"INSUFFICIENT_OR_BASELINE","publishable":False}
    if len(days)<10:return result
    boundary=days[int(len(days)*.7)]
    validation=Scores();holdout=Scores()
    for s in samples:
        x,y=s["score"];y_=0 if x>y else 1 if x==y else 2
        bucket=validation if s["date"]<boundary else holdout
        freq=s["frequency"];n=sum(freq.values())
        bucket.add("FREQUENCY",[(freq.get(i,0)+1)/(n+3) for i in range(3)],y_)
        for name in CANDIDATES:bucket.add(name,cup_probs(s["gap"],s["mean"],name),y_)
    v,t=validation.report(),holdout.report()
    chosen=min(v,key=lambda k:(v[k]["log_loss"],k)) if v else None
    result.update(holdout_start=boundary,validation=v,holdout=t,selected=chosen)
    if chosen in CANDIDATES and v[chosen]["matches"]>=100 and t.get(chosen,{}).get("matches",0)>=100 and t[chosen]["log_loss"]<t["FREQUENCY"]["log_loss"] and t[chosen]["brier"]<=t["FREQUENCY"]["brier"]:
        result["decision"]="EXPERIMENTAL_CANDIDATE"
    return result
