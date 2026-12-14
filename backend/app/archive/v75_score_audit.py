"""Local corroboration only. Never bundle OpenLigaDB records with the public-domain feed."""
from collections import Counter, defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo
import json
from pathlib import Path

from app.archive.v75_history import Reader, digest, encode, norm, require, signatures, immutable

SCOPE = {"bl1": "de.bl1", "bl2": "de.2", "pl": "en.pl", "laliga": "es.1", "seriea": "it.1"}
HISTORY = "9f7f460bc447c2eac21dbc5097047e20f6d335a240786296089f9bf960bd14ae"


def confirmed(rows, events, league_id, year):
    """Resolve names by schedule alone, then check both team IDs, order, date and regulation."""
    teams = defaultdict(set)
    matches = defaultdict(list)
    schedule = []
    for event in events:
        require(event["leagueId"] == league_id and int(event["leagueSeason"]) == year)
        t = datetime.fromisoformat(event["matchDateTimeUTC"].replace("Z","+00:00"))
        require(t.utcoffset() is not None)
        day = t.astimezone(ZoneInfo("Europe/Istanbul")).date().isoformat()
        pair = [event["team1"], event["team2"]]
        names = [team["teamName"] for team in pair]
        for team in pair:
            teams[team["teamName"]].add(team["teamId"])
        schedule.append((day,*names))
        matches[day,*names].append(event)
    ref = signatures(schedule)
    aliases = {}
    for name,sig in signatures(rows).items():
        options = [other for other,dates in ref.items() if len(sig & dates)>=10
                   and len(sig & dates)>=.9*len(sig)]
        if len(options)==1:
            other=options[0]
            a,b=norm(other),norm(name)
            if min(len(a),len(b))>=3 and (a in b or b in a) and len(teams[other])==1:
                aliases[name]=other
    mapped = Counter(next(iter(teams[n])) for n in aliases.values())
    for day,h,a,x,y in rows:
        if h not in aliases or a not in aliases:
            continue
        found=matches[day,aliases[h],aliases[a]]
        if len(found)!=1 or found[0]["matchIsFinished"] is not True:
            continue
        ev=found[0]
        ids=[ev[k]["teamId"] for k in ("team1","team2")]
        if len(set(ids))!=2 or any(type(i)!=int or i<=0 or mapped[i]!=1 for i in ids):
            continue
        final=[s for s in ev["matchResults"] if s["resultTypeID"]==2]
        if len(final)!=1 or final[0].get("resultTypeKind")!="After90Minutes":
            continue
        score=[final[0]["pointsTeam1"],final[0]["pointsTeam2"]]
        if not all(type(v) is int and v>=0 for v in score):
            continue
        yield dict(match=digest(encode([day,h,a,x,y])),receipt=digest(encode(ev)),
                   agrees=score==[x,y])


def audit(history, proof, base):
    reader=Reader(lambda key,n:(history/key).read_bytes(),HISTORY)
    leagues=json.loads((proof/"oldb-leagues.json").read_bytes())
    source=defaultdict(list)
    for i in range(len(base.parts)):
        for r in base.partition(i):
            d=r["kickoff_utc"].astimezone(ZoneInfo("Europe/Istanbul")).date().isoformat()
            source[r["league"],r["season"]].append((d,r["home_team"],r["away_team"],r["home_score"],r["away_score"]))
    reviews=json.loads(Path(__file__).with_name("v75_score_reviews.json").read_bytes())
    reviewed={digest(encode([[league,season],digest(encode(row))])):url
              for league,season,*row,url in reviews}
    evidence={}
    counts=Counter()
    hashes={}
    for path in sorted((proof/"odbl").glob("*.json"))+[proof/"pl-2026.json",proof/"bl1-2026.json"]:
        shortcut,y=path.stem.split("-")
        year=int(y)
        key=(SCOPE[shortcut],f"{year}-{year+1}")
        league_id,=[r["leagueId"] for r in leagues if r["leagueShortcut"]==shortcut and str(r["leagueSeason"])==y]
        if key in source:
            require(key not in reader.parts)
            kind,rows="base",source[key]
        elif key in reader.parts:
            kind="history"
            rows=[(r["date"],r["home_team"],r["away_team"],r["home_score"],r["away_score"])
                  for r in reader.read(*key).to_pylist()]
        else:
            continue
        raw=path.read_bytes()
        hashes[path.name]=digest(raw)
        for item in confirmed(rows,json.loads(raw),league_id,year):
            mid=digest(encode([key,item["match"]]))
            require(mid not in evidence)
            if not item["agrees"] and mid in reviewed:
                item["supporting_report"]=reviewed[mid]
                counts[kind+"_reviewed"]+=1
            elif not item["agrees"]:
                counts["quarantine"]+=1
            evidence[mid]=item
            counts[kind+("_matched" if item["agrees"] else "_conflict")]+=1
    doc=encode(dict(history=HISTORY,base=base.pin,inputs=hashes,evidence=evidence,
                    attribution="OpenLigaDB (www.openligadb.de), ODbL 1.0",counts=dict(counts),
                    publishable=False,training=False))
    immutable(proof/("score-audit-"+digest(doc)+".json"),doc)
    return counts,digest(doc)
