"""Retrospective views only. Signed prematch reports keep the original evidence pin."""
from datetime import datetime
from functools import lru_cache
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

IST = ZoneInfo("Europe/Istanbul")
FIELDS = ("corners","first_half_corners","yellow_cards","red_cards")


def uid(mid):
    return str(uuid5(NAMESPACE_URL, "ma-analiz/bzzoiro/match/" + str(mid)))


def summary(a):
    parts = []
    for p in a.parts:
        c = p["coverage"]
        counts = dict(regulation=p["rows"], corners=c["home_corners"],
                      first_half_corners=c["first_half_home_corners"],
                      yellow_cards=c["home_yellow_cards"], red_cards=c["home_red_cards"])
        parts.append(dict(league=p["league"], season=p["season"], updated=p["updated"],
                          counts=counts, sha256=p["sha256"], blocked=False))
    return parts


def adapt(r):
    row = dict(r, date=r["kickoff_utc"].astimezone(IST).date().isoformat(),
               regulation=(r["home_score"],r["away_score"]))
    if isinstance(row["technical_observed_at"], str):
        row["technical_observed_at"] = datetime.fromisoformat(row["technical_observed_at"])
        if not row["technical_observed_at"].tzinfo:
            raise ValueError("TECHNICAL_TIMESTAMP")
    for k in FIELDS:
        pair = tuple(r.get("first_half_"+s+"_corners" if k=="first_half_corners" else s+"_"+k)
                     for s in ("home","away"))
        row[k] = pair if None not in pair and r["technical_observed_at"] else None
    return row


@lru_cache(maxsize=1)
def index(a):
    return {uid(mid):(i,j,datetime.fromisoformat(t).astimezone(IST).date().isoformat())
            for i,p in enumerate(a.parts) for j,(mid,t) in enumerate(p["index"])}


@lru_cache(maxsize=8)
def listing(a, league, season, team, day):
    items = []
    total = 0
    entries = sorted(index(a).items(), key=lambda x:(x[1][2],x[0]), reverse=True)
    for key,(i,j,d) in entries:
        p = a.parts[i]
        if (league and league!=p["league"]) or (season and season!=p["season"]) or (day and d!=day):
            continue
        if team or len(items)<60:
            r = a.partition(i)[j]
            if team.casefold() not in (r["home_team"]+" "+r["away_team"]).casefold():
                continue
            if len(items)<60:
                items.append(dict(id=key, league=p["league"], date=d, home_team=r["home_team"],
                                  away_team=r["away_team"],kickoff_utc=r["kickoff_utc"],
                                  regulation=[r["home_score"],r["away_score"]],provider_match_id=r["provider_match_id"]))
        total += 1
    return dict(items=items,total=total,partitions=summary(a),manifest=a.pin,source="BZZOIRO_V72")


def related(a,target):
    ids = {target[s+"_provider_team_id"] for s in ("home","away")}
    for i,p in enumerate(a.parts):
        if p["league"] == target["league"] and ids.intersection(p["teams"]):
            for r in a.partition(i):
                if ids.intersection((r["home_provider_team_id"],r["away_provider_team_id"])):
                    yield adapt(r)
