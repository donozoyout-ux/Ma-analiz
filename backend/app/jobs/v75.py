"""Combined local worker. No scheduler, network publisher or Telegram enabled by default."""
from contextlib import closing
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
from time import time_ns

from filelock import FileLock
from app.analysis.v75 import cycle, digest, stats
from app.jobs import v6610_daily as daily, v671_daily, v741_odds_daily as odds, v742_odds_transfer
from app.storage import v68, v671, v741_odds, v742_odds_summary
from app.storage.r2_daily import IST, canonical
from app.storage.r2 import InMemoryObjectStore


def private_report(day, summary):
    s = summary["1"]
    return (f"{day} · Deneysel ana tahminler\nDoğru {s['correct']} · Yanlış {s['wrong']} · "
            f"Bekleyen {s['pending']} · İptal {s['void']}")


def notify(folder, day, summary, recipient, send=None):
    # Private positive chat ID only. Claim before delivery; uncertain sends require manual review.
    if send is None or type(recipient) is not int or recipient <= 0:
        return False
    folder.mkdir(parents=True,exist_ok=True)
    key = digest(["v75-stats",str(day),recipient])
    try:
        with (folder/key).open("x") as f:
            f.write("claimed")
    except FileExistsError:
        return False
    send(recipient, private_report(day,summary))
    return True


def stage(root, folder, cal, now):
    folder.mkdir(exist_ok=True,parents=True)
    with daily.exclusive(root):
        state = daily.read_file(root/"state.json")
        today = now.astimezone(IST).date()
        days = {d:rows for d,rows in state["days"].items() if -7 <= (today-date.fromisoformat(d)).days <= 7}
        objects, pins = {}, {}
        for d,rows in sorted(days.items()):
            raw = v671.package(state,d)
            pin = sha256(raw).hexdigest()
            v68.inspect(v671.validate(raw,d,pin))
            path = v671.key(d,pin)
            target = folder/path
            target.parent.mkdir(parents=True,exist_ok=True)
            if not target.exists():
                with target.open("xb") as f:
                    f.write(raw)
            if target.read_bytes()!=raw:
                raise ValueError("LOCAL_CONFLICT")
            pins[d]=pin
            objects[path]=raw
        base=root/"odds-v741"
        history, summaries, prices = {}, {}, {}
        if (base/"latest-pins.json").exists():
            index=daily.read_file(base/"latest-pins.json")
            history={d:index[d]["history_pin"] for d in sorted(days.keys() & index.keys())[-8:]}
            if history:
                plan, files = v742_odds_transfer.prepare(base/"outbox",history,now)
                summaries=plan["summary_pins"]
                if any(index[d]["summary_pin"]!=s for d,s in summaries.items()):
                    raise ValueError("SUMMARY_CONFLICT")
                objects.update(files)
                for d,pin in history.items():
                    for row in days[d]:
                        if row["league_id"] not in v741_odds.LEAGUES or row.get("schedule_conflict"):
                            continue
                        ident=v741_odds.identity(row)
                        rows=v741_odds.read_match(lambda k,n:files[k],d,pin,ident,now)
                        if rows:
                            prices[row["id"]]=rows
        path=folder/"book.json"
        book=daily.read_file(path) if path.exists() else {}
        cycle(book,state,cal,prices,now)
        daily.checkpoint(path,book)
        # Never expose private history through the public dashboard.
        summary=stats(book,today)
        extra=dict(day=str(today),history=history,summary=summaries,stats=summary)
        for kind,doc in (("book",book),("calibration",cal)):
            raw=canonical(doc)
            if len(raw)>4_000_000:
                raise ValueError("PRIVATE_LIMIT")
            extra[kind]=digest(doc)
            objects[f"v75/{kind}/{digest(doc)}.json"]=raw
        return objects,pins,extra


def run(root, folder, cal, *, token=None):
    # Existing jobs each take worker.lock. This outer lock also serializes complete cycles.
    folder.mkdir(parents=True,exist_ok=True)
    with FileLock(str(root/"v75.lock"),timeout=0):
        if token:
            result=daily.tick(root,technical_review=True)
            if (result["status"]=="OK" or not (root/"pins.json").exists()
                    or (root/"state.json").stat().st_mtime_ns>(root/"pins.json").stat().st_mtime_ns):
                v671_daily.stage(root,result["r2"])
            captured=odds.tick(root,execute=True,token=token,automatic=True)
            if captured["status"]=="STOPPED":
                raise RuntimeError("ODDS_STOPPED")
        return stage(root,folder,cal,daily.clock())


def local_tick(root, folder, token):
    if not token:
        raise ValueError("TOKEN_REQUIRED")
    with FileLock(str(folder/"publish-stage.lock"),timeout=0):
        return _local_tick(root,folder,token)


def _local_tick(root,folder,token):
    cal=daily.read_file(folder/"cal.json")
    if cal.get("method")!="platt-v2":
        raise ValueError("CALIBRATION_UPGRADE_REQUIRED")
    objects,pins,extra=run(root,folder,cal,token=token)
    for k,raw in objects.items():
        path=folder/"outbox"/k
        path.parent.mkdir(exist_ok=True,parents=True)
        if not path.exists():
            with path.open("xb") as stream:
                stream.write(raw)
        if path.read_bytes()!=raw:
            raise ValueError("STAGING_CONFLICT")
    daily.checkpoint(folder/"pending.json",dict(keys=list(objects),pins=pins,extra=extra))
    return dict(status="LOCAL_OK",objects=len(objects),stats=extra["stats"],production_writes=0)


def pending(folder, signer, store=None, approved=None):
    # Signing is separate from both the worker and the public server.
    doc=daily.read_file(folder/"pending.json")
    if not doc["pins"] or not doc["keys"]:
        raise ValueError("EMPTY_RELEASE")
    files={}
    for k in doc["keys"]:
        if not k.startswith(("v671/daily/","v741/odds/","v75/book/","v75/calibration/")) or ".." in k or "\\" in k:
            raise ValueError("INVALID_SCOPE")
        raw=(folder/"outbox"/k).read_bytes()
        if sha256(raw).hexdigest() not in k:
            raise ValueError("OUTBOX_HASH")
        files[k]=raw
    plan,files=release(folder,(files,doc["pins"],doc["extra"]),None,signer)
    writes=sync(store,plan,files,approved=approved) if store is not None else 0
    return dict(plan=plan,approval=digest(plan),writes=writes)


def release(folder, prepared, version, signer):
    objects,pins,extra=prepared
    if version is None:
        marker=folder/"last-release.json"
        fingerprint=digest([pins,extra,signer.public_key().public_bytes_raw().hex()])
        with FileLock(str(folder/"release.lock"),timeout=0):
            last=daily.read_file(marker) if marker.exists() else {}
            if last.get("fingerprint")==fingerprint:
                version=last["version"]
            else:
                version=max(time_ns()//1000,last.get("version",0)+1)
                daily.checkpoint(marker,dict(version=version,fingerprint=fingerprint))
    key,raw=v68.manifest(folder,pins,version,signer,supplement=extra)
    if len(raw)>16384:
        raise ValueError("INDEX_LIMIT")
    files={**objects,key:raw}
    plan=dict(bucket=v68.BUCKET,index=key,objects=[
        dict(key=k,sha256=sha256(v).hexdigest(),bytes=len(v)) for k,v in files.items()])
    return plan,files


def sync(store, plan, files, *, approved=None):
    if not isinstance(store,InMemoryObjectStore):
        import os
        if os.getenv("MA_ANALIZ_R2_READ_ONLY")=="1" or os.getenv("RENDER")=="true" or os.getenv("MA_ANALIZ_WEB_READ_ONLY")=="true":
            raise PermissionError("READ_ONLY")
        if getattr(store,"bucket",None)!=v68.BUCKET or approved!=digest(plan):
            raise PermissionError("EXACT_PLAN_ONLY")
    entries=plan["objects"]
    if (plan["bucket"]!=v68.BUCKET or entries[-1]["key"]!=plan["index"]
            or not plan["index"].startswith(v68.PREFIX) or len(entries)!=len(files)):
        raise ValueError("PLAN_SCOPE")
    missing=[]
    def verify(k):
        if store.get_object_bounded(k,len(files[k]))!=files[k]:
            raise ValueError("REMOTE_CONFLICT")
    for entry in entries:
        k=entry["key"]
        if (not k.startswith(("v671/daily/","v741/odds/","v75/book/","v75/calibration/",v68.PREFIX))
                or ".." in k or entry["bytes"]!=len(files[k])
                or sha256(files[k]).hexdigest()!=entry["sha256"] or entry["sha256"] not in k):
            raise ValueError("PLAN_HASH")
        if store.head_object(k) is None:
            missing.append(k)
        else:
            verify(k)
    writes=0
    for k in missing:
        try:
            store.put_object_if_absent(k,files[k],content_type="application/json")
            writes+=1
        except FileExistsError:
            pass
        verify(k)
    return writes


def verify_extra(client, extra, candidate):
    if set(extra["history"])!=set(extra["summary"]) or len(extra["history"])>8:
        raise ValueError("ODDS_SCOPE")
    now=daily.clock()
    def fetch(key,pin,limit):
        obj=client.get_object(Bucket=v68.BUCKET,Key=key)
        with closing(obj["Body"]) as stream:
            raw=stream.read(limit+1)
        if len(raw)>limit or sha256(raw).hexdigest()!=pin:
            raise ValueError("HASH")
        return raw
    for d,p in extra["summary"].items():
        hp=extra["history"][d]
        fetch(v741_odds.day_key(d,hp),hp,v741_odds.MAX_OBJECT)
        raw=fetch(v742_odds_summary.summary_key(d,p),p,v742_odds_summary.MAX_SUMMARY)
        entries=v742_odds_summary.decode(raw,d,p,hp,now)
        v742_odds_summary.for_fixtures(entries,candidate["days"][d])
    fetch("v75/calibration/"+extra["calibration"]+".json",extra["calibration"],4_000_000)
    book=json.loads(fetch("v75/book/"+extra["book"]+".json",extra["book"],4_000_000))
    if stats(book,date.fromisoformat(extra["day"]))!=extra["stats"]:
        raise ValueError("METRIC_CONFLICT")
    return extra
