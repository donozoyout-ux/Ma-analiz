"""Bounded, opt-in Telegram worker reading only verified signed R2 releases.

The local receipt directory must be persistent and have exactly one owner.
No R2 PUT, SQL, model training, provider requests or forecast publication.
"""
from argparse import ArgumentParser
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import logging
import os
from pathlib import Path

import httpx
from app.storage.r2_daily import IST, canonical
from app.notifications.v82_summary import daily_summary
from app.notifications.v82_setup import call, check_group
from app.analysis.v81_paper_coupon import daily_coupon


def append_file(path, payload):
    with path.open("xb") as f:
        f.write(canonical(payload))
        f.flush()
        os.fsync(f.fileno())


class LocalReceipts:
    def __init__(self, root):
        self.root=Path(root)
        if not self.root.is_dir():
            raise ValueError("PERSISTENT_RECEIPT_DIRECTORY_REQUIRED")

    def claim(self, day, kind, text):
        key=sha256((kind+":"+day).encode()).hexdigest()
        try:
            append_file(self.root/(key+".claim"),dict(day=day,kind=kind,
                        text_sha256=sha256(text.encode()).hexdigest()))
        except FileExistsError:
            return None
        return key

    def receipt(self,key,status):
        append_file(self.root/(key+".receipt"),dict(status=status))


def due_summary(now):
    local=now.astimezone(IST)
    if (local.hour,local.minute)>=(23,55):
        return local.date().isoformat()
    if local.hour<2:
        return (local.date()-timedelta(days=1)).isoformat()
    return None


def tick(state, version, now, ledger, *, client=None, token=None, chat=None, send=False):
    if type(version) is not int or version<=0 or now.tzinfo is None:
        raise ValueError("SIGNED_RELEASE_REQUIRED")
    today=now.astimezone(IST).date().isoformat()
    coupon=daily_coupon(state,now,today)
    report=dict(signed_version=version, coupon_status=("PRIVATE_PREVIEW_ONLY" if coupon else "NO_ELIGIBLE_COUPON"),
                coupon_delivery="BLOCKED_NON_PUBLISHABLE", summary="NOT_DUE",r2_put=0)
    day=due_summary(now)
    if not day:
        return report
    text=daily_summary(state,now,day)
    report["summary_day"]=day
    report["summary"]="PREVIEW_ONLY"
    if not send:
        return report
    if client is None or not token or not chat:
        raise ValueError("TELEGRAM_CONFIGURATION_REQUIRED")
    check_group(client,token,chat)
    key=ledger.claim(day,"daily-summary",text)
    if key is None:
        report["summary"]="DEDUPED_OR_UNCERTAIN"
        return report
    try:
        result=call(client,token,"sendMessage",{"chat_id":chat,"text":text,"protect_content":True})
        if str(result.get("chat",{}).get("id"))!=chat or not result.get("message_id"):
            raise ValueError("DELIVERY_UNCERTAIN")
    except Exception:
        ledger.receipt(key,"UNCERTAIN")
        report["summary"]="UNCERTAIN"
        return report
    ledger.receipt(key,"SENT")
    report["summary"]="SENT"
    return report


def main():
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("--receipts",required=True,type=Path)
    parser.add_argument("--send-summary",action="store_true")
    args=parser.parse_args()
    if os.getenv("RENDER") or os.getenv("CI"):
        raise SystemExit("LOCAL_PERSISTENT_WORKER_ONLY")
    if (os.getenv("MA_ANALIZ_STORAGE_MODE")!="r2_only" or
            os.getenv("MA_ANALIZ_R2_READ_ONLY")!="1" or os.getenv("DATABASE_URL")):
        raise SystemExit("R2_READ_ONLY_REQUIRED")
    if args.send_summary and os.getenv("TELEGRAM_SUMMARY_ENABLED")!="1":
        raise SystemExit("EXPLICIT_TELEGRAM_ENABLE_REQUIRED")
    logging.getLogger("httpx").setLevel(logging.CRITICAL)
    logging.getLogger("httpcore").setLevel(logging.CRITICAL)
    from app.jobs.v79_settlement_audit import read_state
    from filelock import FileLock
    try:
        ledger=LocalReceipts(args.receipts)
        with FileLock(str(args.receipts/"worker.lock"),timeout=0):
            state,version=read_state()
            with httpx.Client(timeout=15,follow_redirects=False,trust_env=False) as client:
                report=tick(state,version,datetime.now(timezone.utc),ledger,client=client,
                    token=os.getenv("TELEGRAM_BOT_TOKEN"),chat=os.getenv("TELEGRAM_CHAT_ID"),send=args.send_summary)
        print(json.dumps(report,ensure_ascii=False))
    except SystemExit:
        raise
    except Exception:
        # Never emit exceptions containing URLs, credentials or private payloads.
        raise SystemExit("TELEGRAM_WORKER_STOPPED_CHECK_CONFIGURATION") from None


if __name__=="__main__":
    main()
