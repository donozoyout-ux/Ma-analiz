"""Immutable pre-match consensus observation archives; no network or remote writer."""
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from uuid import UUID, NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

from app.jobs.v74_consensus_pilot import FIELDS, normalize, instant, require
from app.storage.r2_daily import canonical

PREFIX = "v741/odds/"
IST = ZoneInfo("Europe/Istanbul")
MAX_ROWS = 256
MAX_OBJECT = 512_000
MAX_DAY = 500
HASH = re.compile(r"[a-f0-9]{64}")
LEAGUES = {"en.pl":1,"es.1":3,"it.1":4,"de.bl1":5,"fr.1":6,"be.1":14,
           "uefa.cl":7,"uefa.el":8,"uefa.ecl":83,
           # V110 (account-holder approval 2027-01-01/02): European top divisions
           # + major second tiers enter the on-demand odds queue, so their matches
           # can price into coupons. Native ids agree with the archive registry
           # (pinned by test). tr.2 stays out exactly like tr.1 - Turkish source
           # scope review is pending - never guessed into scope.
           "at.1":96,"cz.1":99,"dk.1":84,"fi.1":55,"pl.1":25,"ro.1":23,
           "sk.1":109,"se.1":26,"ch.1":15,"no.1":54,"bg.1":22,
           "it.2":100,"fr.2":89,"nl.2":108,"pt.2":88,"es.2":38,"sco.2":130}


def digest(raw):
    return sha256(raw).hexdigest()


def identity(fixture):
    native = fixture["source_match_id"]
    require(isinstance(native, str) and native.isdecimal() and str(int(native)) == native and int(native)>0,
            "NATIVE_ID")
    mid = str(uuid5(NAMESPACE_URL, "ma-analiz/bzzoiro/match/"+native))
    kickoff = instant(fixture["kickoff_time"])
    h,a = (fixture[s+"_provider_team_id"] for s in ("home","away"))
    require(fixture["id"] == mid and fixture["source"] == "bzzoiro"
            and fixture["league_id"] in LEAGUES and type(h) is int and type(a) is int
            and min(h,a)>0 and h!=a and fixture["date"]==kickoff.astimezone(IST).date().isoformat(), "IDENTITY")
    return dict(match_id=mid,event_id=int(native),league=fixture["league_id"],
                home_id=h,away_id=a,kickoff=kickoff.isoformat(),day=fixture["date"])


def validate_identity(i):
    require(isinstance(i,dict) and set(i)=={"match_id","event_id","league","home_id","away_id","kickoff","day"},"IDENTITY_FIELDS")
    require(type(i["event_id"]) is int and i["event_id"]>0,"EVENT_ID")
    expected=identity(dict(id=i["match_id"],source="bzzoiro",source_match_id=str(i["event_id"]),
                           league_id=i["league"],home_provider_team_id=i["home_id"],
                           away_provider_team_id=i["away_id"],kickoff_time=i["kickoff"],date=i["day"]))
    require(i==expected,"IDENTITY_CANONICAL")
    return i


def observation(i, payload, observed, event_hash, odds_hash):
    validate_identity(i)
    row=normalize(payload,i["event_id"],instant(i["kickoff"]),observed)
    require(all(isinstance(h,str) and HASH.fullmatch(h) for h in (event_hash,odds_hash)),"EVIDENCE_HASH")
    return dict(observed_at=row["observed_at"],provider_last_polled_at=row["provider_last_polled_at"],
                odds=row["odds"],event_sha256=event_hash,odds_sha256=odds_hash)


def validate_rows(i,rows,now):
    validate_identity(i)
    require(isinstance(rows,list) and 0<len(rows)<=MAX_ROWS,"ROW_LIMIT")
    previous=None
    polls={}
    for row in rows:
        require(set(row)=={"observed_at","provider_last_polled_at","odds","event_sha256","odds_sha256"},"ROW_FIELDS")
        observed=instant(row["observed_at"])
        require(observed<=now and (previous is None or observed>previous),"OBSERVATION_ORDER")
        require(set(row["odds"])==set(FIELDS),"ODDS_FIELDS")
        require(row==observation(i,{"event_id":i["event_id"],"last_update_at":row["provider_last_polled_at"],
                    "odds":row["odds"]},observed,row["event_sha256"],row["odds_sha256"]),"OBSERVATION_CANONICAL")
        polled=instant(row["provider_last_polled_at"])
        require(not polls or polled>=max(polls),"POLL_REGRESSION")
        require(polled not in polls or polls[polled]==row["odds"],"POLL_CONFLICT")
        polls[polled]=row["odds"]
        previous=observed
    return rows


def encode_match(i,rows,now):
    validate_rows(i,rows,now)
    raw=canonical(dict(schema="bzzoiro/consensus/v741",identity=i,observations=rows,
                       source="bzzoiro",license="bzzoiro",opening=None,closing=None,publishable=False))
    require(len(raw)<=MAX_OBJECT,"OBJECT_LIMIT")
    return raw


def decode_match(raw,pin,expected,now):
    require(0<len(raw)<=MAX_OBJECT and HASH.fullmatch(pin) and digest(raw)==pin,"OBJECT_HASH")
    doc=json.loads(raw)
    require(doc["identity"]==expected and encode_match(expected,doc["observations"],now)==raw,"OBJECT_SCOPE")
    return doc["observations"]


def match_key(i,pin):
    validate_identity(i)
    require(HASH.fullmatch(pin),"PIN")
    return f"{PREFIX}{i['day']}/{i['match_id']}/{pin}.json"


def day_key(day,pin):
    require(date.fromisoformat(day).isoformat()==day and HASH.fullmatch(pin),"DAY_PIN")
    return f"{PREFIX}{day}/manifest-{pin}.json"


def immutable(path,raw):
    path.parent.mkdir(parents=True,exist_ok=True)
    try:
        with path.open("xb") as f:
            f.write(raw)
    except FileExistsError:
        require(path.read_bytes()==raw,"IMMUTABLE_CONFLICT")


def stage_day(folder,day,items,now):
    """Local only. Each item is (verified identity, chronological observations)."""
    require(0<len(items)<=MAX_DAY,"DAY_SIZE")
    entries={}
    plan=[]
    for i,rows in sorted(items,key=lambda x:x[0]["match_id"]):
        require(i["day"]==day and i["match_id"] not in entries,"DAY_SCOPE")
        raw=encode_match(i,rows,now)
        pin=digest(raw)
        key=match_key(i,pin)
        immutable(folder/key,raw)
        decode_match((folder/key).read_bytes(),pin,i,now)
        entries[i["match_id"]]=dict(sha256=pin,bytes=len(raw))
        plan.append(dict(key=key,sha256=pin,bytes=len(raw)))
    raw=canonical(dict(schema="bzzoiro/consensus-day/v741",day=day,entries=entries,publishable=False))
    pin=digest(raw)
    key=day_key(day,pin)
    immutable(folder/key,raw)
    plan.append(dict(key=key,sha256=pin,bytes=len(raw)))
    # A content-addressed transfer plan only; no writer is implemented.
    immutable(folder/(pin+".plan.json"),canonical(plan))
    return pin,plan


def read_match(read,day,pin,i,now):
    """Bounded GET callback. No listing, writes or lookup of arbitrary match IDs."""
    validate_identity(i)
    require(day==i["day"],"DAY_SCOPE")
    raw=read(day_key(day,pin),MAX_OBJECT)
    require(0<len(raw)<=MAX_OBJECT and digest(raw)==pin,"MANIFEST_HASH")
    doc=json.loads(raw)
    require(set(doc)=={"schema","day","entries","publishable"} and doc["schema"]=="bzzoiro/consensus-day/v741"
            and doc["day"]==day and doc["publishable"] is False and canonical(doc)==raw
            and 0<len(doc["entries"])<=MAX_DAY,"MANIFEST_SCOPE")
    for mid,entry in doc["entries"].items():
        require(str(UUID(mid))==mid and set(entry)=={"sha256","bytes"} and HASH.fullmatch(entry["sha256"])
                and type(entry["bytes"]) is int and 0<entry["bytes"]<=MAX_OBJECT,"MANIFEST_ENTRY")
    entry=doc["entries"].get(i["match_id"])
    if entry is None:
        return []
    raw=read(match_key(i,entry["sha256"]),entry["bytes"])
    require(len(raw)==entry["bytes"],"OBJECT_SIZE")
    return decode_match(raw,entry["sha256"],i,now)


def display_rows(rows):
    # App display only: no provider IDs, raw response hashes or bulk export.
    return [dict(observed_at=r["observed_at"],provider_last_polled_at=r["provider_last_polled_at"],odds=r["odds"])
            for r in rows]
