"""Explicit immutable odds transfer plan, bounded readback and conditional creation.
Default is local-only. Remote apply requires separate, exact plan approval.
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from botocore.config import Config
from app.core.config import get_settings
from app.jobs.v667_transfer import BUCKET
from app.jobs.v6610_daily import exclusive
from app.storage import v741_odds as ar, v742_odds_summary as summary
from app.storage.r2 import R2ObjectStore, InMemoryObjectStore
from app.storage.r2_daily import canonical
from app.jobs.v74_consensus_pilot import require

MAX_OBJECTS=200
MAX_BYTES=16_000_000


def local_read(folder,key,limit):
    path=folder/key
    require(path.is_file() and 0<path.stat().st_size<=limit,"LOCAL_OBJECT_SIZE")
    raw=path.read_bytes()
    require(0<len(raw)<=limit,"LOCAL_OBJECT_SIZE")
    return raw


def prepare(folder,pins,now):
    require(isinstance(pins,dict) and 0<len(pins)<=8,"DAY_PINS")
    objects={}
    summaries={}
    def add(key,raw):
        require(key.startswith(ar.PREFIX) and key not in objects,"TRANSFER_SCOPE")
        objects[key]=raw
        require(len(objects)<=MAX_OBJECTS and sum(map(len,objects.values()))<=MAX_BYTES,"TRANSFER_LIMIT")
    for day,pin in sorted(pins.items()):
        key=ar.day_key(day,pin)
        raw=local_read(folder,key,ar.MAX_OBJECT)
        require(ar.digest(raw)==pin,"MANIFEST_HASH")
        doc=json.loads(raw)
        require(set(doc)=={"schema","day","entries","publishable"} and doc["schema"]=="bzzoiro/consensus-day/v741"
                and doc["day"]==day and doc["publishable"] is False and canonical(doc)==raw
                and 0<len(doc["entries"])<=ar.MAX_DAY,"MANIFEST_SCOPE")
        items=[]
        for mid,entry in sorted(doc["entries"].items()):
            require(str(UUID(mid))==mid and set(entry)=={"sha256","bytes"} and ar.HASH.fullmatch(entry["sha256"])
                    and type(entry["bytes"]) is int and 0<entry["bytes"]<=ar.MAX_OBJECT,"ENTRY_SCOPE")
            mk=f"{ar.PREFIX}{day}/{mid}/{entry['sha256']}.json"
            mr=local_read(folder,mk,entry["bytes"])
            require(len(mr)==entry["bytes"],"ENTRY_SIZE")
            i=json.loads(mr)["identity"]
            require(ar.match_key(i,entry["sha256"])==mk,"ENTRY_IDENTITY")
            rows=ar.decode_match(mr,entry["sha256"],i,now)
            items.append((i,rows))
            add(mk,mr)
        add(key,raw)
        sp=summary.stage(folder,day,pin,items,now)
        sk=summary.summary_key(day,sp)
        sr=local_read(folder,sk,summary.MAX_SUMMARY)
        summary.decode(sr,day,sp,pin,now)
        add(sk,sr)
        summaries[day]=sp
    # Match objects first, then history manifest, then summary. No mutable index.
    ordered=sorted(objects,key=lambda k:("/summary-" in k, "/manifest-" in k, k))
    plan=dict(schema="v742/odds-transfer",bucket=BUCKET,history_pins=pins,summary_pins=summaries,
              objects=[dict(key=k,bytes=len(objects[k]),sha256=ar.digest(objects[k])) for k in ordered])
    return plan,objects


def plan_hash(plan,target):
    return ar.digest(canonical(dict(plan=plan,target=target)))


def transfer(store,plan,objects,*,target,approved=None):
    require(plan["bucket"]==BUCKET and set(objects)=={x["key"] for x in plan["objects"]},"TRANSFER_PLAN")
    expected=plan_hash(plan,target)
    if approved is not None and approved!=expected:
        raise PermissionError("PLAN_APPROVAL_REQUIRED")
    def verified(entry):
        key=entry["key"]
        require(key.startswith(ar.PREFIX) and len(objects[key])==entry["bytes"] and
                ar.digest(objects[key])==entry["sha256"],"LOCAL_PLAN_CONFLICT")
        info=store.head_object(key)
        if info is None:
            return False
        require(info.size==entry["bytes"],"REMOTE_SIZE_CONFLICT")
        raw=store.get_object_bounded(key,entry["bytes"])
        require(raw==objects[key],"REMOTE_CONTENT_CONFLICT")
        return True
    # Preflight every object before any mutation, abort on conflict.
    missing=[e for e in plan["objects"] if not verified(e)]
    writes=0
    if approved is not None:
        for e in missing:
            try:
                store.put_object_if_absent(e["key"],objects[e["key"]],content_type="application/json")
                writes+=1
            except FileExistsError:
                pass
            require(verified(e),"REMOTE_READBACK")
        # Validate all objects, including already existing revisions.
        require(all(verified(e) for e in plan["objects"]),"REMOTE_FINAL_READBACK")
    return dict(plan_sha256=expected,objects=len(objects),missing=len(missing),writes=writes,deletes=0,
                history_pins=plan["history_pins"],summary_pins=plan["summary_pins"])


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--worker-root",type=Path,required=True)
    source=p.add_mutually_exclusive_group(required=True)
    source.add_argument("--pins",help="Exact day-to-manifest SHA256 JSON")
    source.add_argument("--pins-file",type=Path,help="UTF-8 JSON file containing exact day-to-manifest pins")
    modes=p.add_mutually_exclusive_group()
    modes.add_argument("--rehearse",action="store_true")
    modes.add_argument("--inspect-remote",action="store_true")
    modes.add_argument("--apply",action="store_true")
    p.add_argument("--approved-plan")
    a=p.parse_args()
    try:
        require(os.name=="nt" and os.getenv("RENDER")!="true","LOCAL_WINDOWS_ONLY")
        require(a.worker_root.resolve()==(Path(os.environ["LOCALAPPDATA"])/"MacAnaliz"/"v671").resolve(),"WORKER_ROOT")
        require((a.worker_root/"state.json").is_file(),"WORKER_STATE_REQUIRED")
        folder=a.worker_root/"odds-v741"/"outbox"
        with exclusive(a.worker_root):
            pins=json.loads(a.pins_file.read_text(encoding="utf-8-sig") if a.pins_file else a.pins)
            plan,objects=prepare(folder,pins,datetime.now(timezone.utc))
        if a.rehearse:
            store=InMemoryObjectStore()
            approval=plan_hash(plan,"isolated")
            first=transfer(store,plan,objects,target="isolated",approved=approval)
            second=transfer(store,plan,objects,target="isolated",approved=approval)
            result=dict(status="ISOLATED_PASS",first=first,rerun=second,production_writes=0)
        elif a.inspect_remote or a.apply:
            cfg=get_settings()
            u=urlsplit(cfg.r2_endpoint or "")
            require(u.scheme=="https" and u.hostname and u.hostname.endswith(".r2.cloudflarestorage.com")
                    and not (u.username or u.password or u.port or u.query or u.fragment) and u.path in ("","/")
                    and cfg.r2_bucket==BUCKET,"R2_TARGET")
            target="https://"+u.hostname+"/"+BUCKET
            expected=plan_hash(plan,target)
            approved=None
            if a.apply:
                require(os.getenv("MA_ANALIZ_R2_READ_ONLY")!="1" and os.getenv("MA_ANALIZ_WEB_READ_ONLY","").lower()!="true"
                        and os.getenv("MA_ANALIZ_V742_TRANSFER_APPROVAL")==expected and a.approved_plan==expected,
                        "SEPARATE_APPROVAL_REQUIRED")
                require(input("Type UPLOAD ODDS "+expected+": ").strip()=="UPLOAD ODDS "+expected,"NOT_APPROVED")
                approved=expected
            store=R2ObjectStore(settings=cfg,client_config=Config(connect_timeout=3,read_timeout=8,retries={"total_max_attempts":1}))
            try:
                require(store.bucket==BUCKET,"BUCKET_SCOPE")
                result=transfer(store,plan,objects,target=target,approved=approved)
                result.update(status="REMOTE_VERIFIED" if a.apply else "REMOTE_INSPECTION",production_writes=result["writes"])
            finally:
                store.client.close()
        else:
            result=dict(status="LOCAL_PLAN",objects=len(objects),bytes=sum(map(len,objects.values())),
                        local_plan_sha256=plan_hash(plan,"local-only"),history_pins=plan["history_pins"],
                        summary_pins=plan["summary_pins"],production_writes=0)
        print(json.dumps(result,ensure_ascii=False))
        return 0
    except Exception as exc:
        print("STOP",type(exc).__name__)
        return 1


if __name__=="__main__":
    raise SystemExit(main())
