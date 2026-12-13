"""One bounded, immutable list projection per day. No provider calls."""
from datetime import date
from uuid import UUID
from app.storage import v741_odds as ar
from app.storage.r2_daily import canonical
from app.jobs.v74_consensus_pilot import FIELDS, instant, require
import json
import math

MAX_SUMMARY=1_000_000


def summary_key(day,pin):
    require(date.fromisoformat(day).isoformat()==day and ar.HASH.fullmatch(pin),"SUMMARY_PIN")
    return f"{ar.PREFIX}{day}/summary-{pin}.json"


def point(r):
    return {k:r[k] for k in ("observed_at","provider_last_polled_at","odds")}


def summarize(i,rows,now):
    ar.validate_rows(i,rows,now)
    return dict(identity=i,first=point(rows[0]),latest=point(rows[-1]),
                observations=len(rows),distinct_polls=len({r["provider_last_polled_at"] for r in rows}))


def validate_point(p,i,now):
    require(set(p)=={"observed_at","provider_last_polled_at","odds"},"SUMMARY_POINT")
    require(instant(p["provider_last_polled_at"])<=instant(p["observed_at"])<instant(i["kickoff"])
            and instant(p["observed_at"])<=now,"SUMMARY_TIME")
    require(set(p["odds"])==set(FIELDS) and any(v is not None for v in p["odds"].values()),"SUMMARY_FIELDS")
    require(all(v is None or (type(v) in (int,float) and math.isfinite(v) and v>1) for v in p["odds"].values()),"SUMMARY_VALUE")


def encode(day,history_pin,entries,now):
    ar.day_key(day,history_pin)
    require(isinstance(entries,dict) and 0<len(entries)<=ar.MAX_DAY,"SUMMARY_LIMIT")
    for mid,s in entries.items():
        require(set(s)=={"identity","first","latest","observations","distinct_polls"},"SUMMARY_FIELDS")
        i=ar.validate_identity(s["identity"])
        require(i["day"]==day and mid==i["match_id"],"SUMMARY_IDENTITY")
        n,p=s["observations"],s["distinct_polls"]
        require(type(n) is int and type(p) is int and 1<=p<=n<=ar.MAX_ROWS,"SUMMARY_COUNTS")
        validate_point(s["first"],i,now)
        validate_point(s["latest"],i,now)
        first,last=s["first"],s["latest"]
        require(instant(first["observed_at"])<=instant(last["observed_at"]) and
                instant(first["provider_last_polled_at"])<=instant(last["provider_last_polled_at"]),"SUMMARY_ORDER")
        require((n==1)==(first["observed_at"]==last["observed_at"]),"SUMMARY_COUNT")
        require((p==1)==(instant(first["provider_last_polled_at"])==instant(last["provider_last_polled_at"])),"SUMMARY_POLL_COUNT")
        require(p>1 or first["odds"]==last["odds"],"SUMMARY_POLL_CONFLICT")
    raw=canonical(dict(schema="bzzoiro/consensus-summary/v742",day=day,history_pin=history_pin,
                       entries=entries,publishable=False))
    require(len(raw)<=MAX_SUMMARY,"SUMMARY_SIZE")
    return raw


def decode(raw,day,pin,history_pin,now):
    require(0<len(raw)<=MAX_SUMMARY and ar.digest(raw)==pin,"SUMMARY_HASH")
    doc=json.loads(raw)
    require(doc["day"]==day and doc["history_pin"]==history_pin and
            encode(day,history_pin,doc["entries"],now)==raw,"SUMMARY_SCOPE")
    return doc["entries"]


def stage(folder,day,history_pin,items,now):
    entries={i["match_id"]:summarize(i,rows,now) for i,rows in items}
    require(len(entries)==len(items),"SUMMARY_DUPLICATE")
    raw=encode(day,history_pin,entries,now)
    pin=ar.digest(raw)
    ar.immutable(folder/summary_key(day,pin),raw)
    decode((folder/summary_key(day,pin)).read_bytes(),day,pin,history_pin,now)
    return pin


def for_fixtures(entries,fixtures):
    # Projection is attached only to the exact current fixture (not arbitrary IDs).
    result={}
    for f in fixtures:
        if f.get("schedule_conflict") or f.get("status") in {"POSTPONED","CANCELLED","CANCELED","REPLACED","UNCONFIRMED"}:
            continue
        s=entries.get(f.get("id"))
        if not s:
            continue
        try:
            if ar.identity(f)!=s["identity"]:
                continue
        except (ValueError,TypeError,KeyError):
            continue
        result[f["id"]]={k:s[k] for k in ("first","latest","observations","distinct_polls")}
    return result
