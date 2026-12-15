"""Bounded local result rehearsal; never publishes or settles on one source."""
from argparse import ArgumentParser
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import httpx

from app.archive.versioned_archive import scope
from app.jobs.v666_daily import technical, TECH
from app.jobs.v79_settlement_audit import read_state, audit
from app.analysis.v6610_learning import evaluate
from app.providers.bzzoiro import BzzoiroProvider
from app.providers.base import ProviderFailure, ProviderRateLimited
from app.storage.r2_daily import instant
from app.storage.r2_prediction_ledger import digest


def check(row, p, raw, now):
    native, season = scope(row["league_id"], row["season"])
    mid = row["source_match_id"]
    if (row["source"] != "bzzoiro" or not mid.isdecimal()
            or row["id"] != p["match_id"]
            or row["id"] != str(uuid5(NAMESPACE_URL, "ma-analiz/bzzoiro/match/"+mid))
            or str(row["provider_season_id"]) != season
            or str(raw["id"]) != mid or str(raw["league_id"]) != native
            or str(raw["season_id"]) != season
            or instant(raw["event_date"]) != instant(row["kickoff_time"])
            or instant(row["kickoff_time"]) != instant(p["kickoff"])
            or p["league"] != row["league_id"]
            or any(row[s+"_provider_team_id"] != raw[s+"_team_id"]
                   or p[s+"_team"] != row[s+"_team"] for s in ("home","away"))
            or instant(p["created_at"]) >= instant(p["kickoff"])
            or instant(p["kickoff"]) >= now):
        raise ValueError("RESULT_IDENTITY")
    if str(raw["status"]).upper() != "FINISHED":
        return None
    score = [raw.get("home_score"),raw.get("away_score")]
    if not all(type(n) is int and n >= 0 for n in score):
        raise ValueError("FINAL_SCORE_MISSING")
    if row.get("status") == "FINISHED" and row.get("score") not in (None,score):
        raise ValueError("FINAL_SCORE_CONFLICT")
    return score


def rehearse(state, provider, now, counter, *, limit=50, include_technical=True):
    working=deepcopy(state)
    counts=Counter()
    observations=[]
    baseline=audit(state,now)
    if not 1 <= limit <= 50:
        raise ValueError("BUDGET")
    rows={r["id"]:r for group in working["days"].values() for r in group}
    for mid,saved in sorted(working["predictions"].items(),
                            key=lambda item: item[1]["payload"]["kickoff"]):
        p=saved["payload"]
        row=rows.get(mid)
        if mid in working["settlements"]:
            counts["ALREADY_SETTLED"]+=1
            continue
        if not row or row.get("schedule_conflict") or mid in working.get("schedule_changes",{}):
            counts["IDENTITY_OR_SCHEDULE_PENDING"]+=1
            continue
        if instant(p["kickoff"])>=now:
            counts["KICKOFF_PENDING"]+=1
            continue
        if counter["requests"]>=limit:
            counts["BUDGET_PENDING"]+=1
            continue
        try:
            scope(row["league_id"],row["season"])
            native=row["source_match_id"]
            if not native.isdecimal() or row["source"]!="bzzoiro":
                raise ValueError("SOURCE_ID")
            raw=provider.get_event(native)
            score=check(row,p,raw,now)
            if score is None:
                counts["NOT_FINISHED"]+=1
                continue
            evidence=dict(match_id=mid,league=row["league_id"],day=row["date"],
                status="FINISHED_SOURCE_REPORTED",score=score,
                source="Bzzoiro", observed_at=datetime.now(timezone.utc).isoformat(), event_sha256=digest(raw))
            # Never turn these into certified results; technical counts can remain missing.
            if include_technical and counter["requests"] <= limit-2:
                fields=technical(provider,native,raw.get("referee_id"))
                evidence.update(fields)
            for field in TECH:
                pair=evidence.get(field)
                if not isinstance(pair,list) or len(pair)!=2 or not all(type(n) is int and n>=0 for n in pair):
                    evidence[field]=None
            row.update(status="FINISHED",score=score,source_observed_at=evidence["observed_at"])
            row.update({k:evidence[k] for k in TECH if evidence[k] is not None})
            observations.append(evidence)
            counts["SINGLE_SOURCE_FINAL"]+=1
        except ProviderRateLimited:
            counts["RATE_LIMIT_STOP"]+=1
            break
        except (ProviderFailure,ValueError,KeyError,TypeError,AttributeError):
            counts["SOURCE_OR_IDENTITY_PENDING"]+=1
    after=evaluate(working,datetime.now(timezone.utc),90)
    provisional=Counter()
    for markets in after["records"].values():
        for item in markets.values():
            if not item["verified"] and item["provisional_correct"] is not None:
                provisional["correct" if item["provisional_correct"] else "incorrect"]+=1
    if working["predictions"] != state["predictions"] or working["settlements"] != state["settlements"]:
        raise ValueError("IMMUTABLE_RECORD_CHANGED")
    return dict(status="LOCAL_REVIEW_ONLY", baseline=baseline, result_counts=dict(counts),
                provisional_single_source=dict(provisional), observations=observations,
                verified_accuracy=baseline["verified_accuracy"], provider_requests=counter["requests"],
                r2_writes=0,database_writes=0,training=False,publishable=False)


def main():
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("--max-requests",type=int,default=50,choices=range(1,51))
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    if args.output.exists():
        raise SystemExit("OUTPUT_ALREADY_EXISTS")
    state,version=read_state()
    if not version:
        raise SystemExit("SIGNED_RELEASE_NOT_CONFIRMED")
    counter={"requests":0}
    def guard(request):
        if (request.method!="GET" or request.url.scheme!="https"
                or request.url.host!="sports.bzzoiro.com"
                or not request.url.path.startswith("/api/v2/")):
            raise ValueError("SOURCE_SCOPE")
        if counter["requests"]>=args.max_requests:
            raise ValueError("BUDGET")
        counter["requests"]+=1
    now=datetime.now(timezone.utc)
    with httpx.Client(timeout=15,follow_redirects=False,event_hooks={"request":[guard]}) as client:
        provider=BzzoiroProvider(base_url="https://sports.bzzoiro.com/api/v2/",client=client,
                                  cache_enabled=False,daily_request_limit=args.max_requests)
        report=rehearse(state,provider,now,counter,limit=args.max_requests)
    report["signed_index_version"]=version
    with args.output.open("x",encoding="utf-8") as f:
        json.dump(report,f,ensure_ascii=False,indent=2)
    print(json.dumps({k:v for k,v in report.items() if k!="observations"},ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
