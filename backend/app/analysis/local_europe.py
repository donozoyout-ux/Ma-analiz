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
        ordered=sorted((r for r in rows if r["date"]<cutoff and r["league"] in TOP|CUPS),key=lambda r:(r["date"],r["league"],r["home_team"],r["away_team"]))
        for _,group in groupby(ordered,key=lambda r:r["date"]):
            batch=list(group);delta=defaultdict(float)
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
                    self.edges[tuple(sorted((h[0],a[0])))]+=1
                    self.matched+=1
                    self.cup_count.update(ids)
                x,y=row["home_score"],row["away_score"]
                score=1 if x>y else .5 if x==y else 0
                d=20*(score-expected(self.ratings[h],self.ratings[a]))
                delta[h]+=d;delta[a]-=d;self.count.update(ids)
                for side,k in zip(("home","away"),ids):self.names[k]=row[side+"_team"]
            for k,v in delta.items():self.ratings[k]+=v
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
    def compare(self,h,a):
        if not h or not a:return None
        h=(h[0],h[2]);a=(a[0],a[2])
        if h[0]==a[0] or not self.connected(h[0],a[0]) or min(self.count[h],self.count[a])<20 or min(self.cup_count[h],self.cup_count[a])<MIN_CLUB:return None
        return {"home":round(self.ratings[h],1),"away":round(self.ratings[a],1),
                "cup_samples":[self.cup_count[h],self.cup_count[a]],"status":"EXPLORATORY_CONNECTED_ELO",
                "probabilities":None,"note":"Cross-league ratings not yet calibrated for match probabilities"}
    def report(self):
        return {"cup_rows":self.cup_rows,"matched":self.matched,"issues":dict(self.issues),
                "edges":[{"leagues":list(k),"matches":n,"eligible":n>=MIN_EDGE} for k,n in sorted(self.edges.items())],
                "minimum_edge":MIN_EDGE,"minimum_club_cup_matches":MIN_CLUB,"publishable":False}
