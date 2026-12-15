"""PC-independent, aggregate-only Telegram report from the public read-only API.

GitHub receipt branch contains only date, message kind and delivery status.
No R2 credentials, SQL, forecasts sent to Telegram, or production writes.
"""
from argparse import ArgumentParser
import base64
from datetime import date, datetime, timedelta, timezone
import json
import logging
import os
import re
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
from app.notifications.v82_setup import call, check_group

IST=ZoneInfo("Europe/Istanbul")
URL="https://ma-analiz-2.onrender.com/api/v1/v6/daily/predictions?recent=true"
REPO="donozoyout-ux/Ma-analiz"
BRANCH="codex/telegram-delivery-receipts"
ROOT="telegram-receipts/"
MARKETS={"1X2","OVER_2_5","BTTS","CORNERS_OVER_9.5","YELLOW_CARDS_OVER_3.5","RED_CARDS_OVER_0.5"}


def aggregate(body, day):
    if date.fromisoformat(day).isoformat()!=day:
        raise ValueError("DAY")
    if (body.get("status")!="EXPERIMENTAL" or body.get("storage")!="R2_VERIFIED"
            or body.get("publishable") is not False):
        raise ValueError("VERIFIED_API_REQUIRED")
    rows=body["predictions"]
    if not isinstance(rows,list) or len(rows)>10000 or body.get("count")!=len(rows):
        raise ValueError("ROW_LIMIT")
    counts=dict(correct=0,incorrect=0,pending=0,insufficient=0)
    seen=set()
    matches=0
    for p in rows:
        mid=p["match_id"]
        if mid in seen:
            raise ValueError("DUPLICATE_MATCH")
        seen.add(mid)
        if p["day"]!=day:
            continue
        if p.get("experimental") is not True or p.get("publishable") is not False or not re.fullmatch(r"[a-f0-9]{64}",p["data_sha256"]):
            raise ValueError("FORECAST_SCOPE")
        created=datetime.fromisoformat(p["created_at"])
        kickoff=datetime.fromisoformat(p["kickoff"])
        if created.tzinfo is None or kickoff.tzinfo is None or created>=kickoff or kickoff.astimezone(IST).date().isoformat()!=day:
            raise ValueError("FORECAST_TIME")
        evaluation=p["evaluation"]
        if set(evaluation)!=MARKETS:
            raise ValueError("MARKET_SCOPE")
        for r in evaluation.values():
            status=r["status"]
            if status not in counts or (status in ("correct","incorrect") and r.get("verified") is not True):
                raise ValueError("UNVERIFIED_RESULT")
            counts[status]+=1
        matches+=1
    return dict(matches=matches,**counts)


def summary(counts,day,*,pilot=False):
    n=counts["correct"]+counts["incorrect"]
    accuracy=f"%{100*counts['correct']/n:.2f}" if n else "hesaplanamadı"
    return ("MAÇ ANALİSTİ | "+("Bağlantı sonrası performans pilotu" if pilot else "Günlük performans")+" | "+day+"\n"
            f"Maç: {counts['matches']} | Pazar kaydı: {sum(counts[k] for k in ('correct','incorrect','pending','insufficient'))}\n"
            f"Kesin tutan: {counts['correct']} | Tutmayan: {counts['incorrect']}\n"
            f"Bekleyen: {counts['pending']} | Yetersiz: {counts['insufficient']}\n"
            f"Kesin isabet: {accuracy} (n={n})\n"
            "Son R2 API anlık görüntüsündeki deneysel kayıtlar; kapsamın tam olduğu varsayılmaz. Bahis önerisi değildir.")


class GitHubReceipts:
    def __init__(self,client,token):
        if not token:
            raise ValueError("RECEIPT_TOKEN_REQUIRED")
        self.client=client
        self.headers={"Authorization":"Bearer "+token,"Accept":"application/vnd.github+json",
                      "X-GitHub-Api-Version":"2022-11-28"}

    def _url(self,key):
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}/(?:daily-summary|pilot-summary)\.(?:claim|receipt)\.json",key):
            raise ValueError("RECEIPT_SCOPE")
        return "https://api.github.com/repos/"+REPO+"/contents/"+quote(ROOT+key,safe="/")

    def _create(self,key,body):
        # Omit SHA so the API can only create a new file, not replace it.
        content=base64.b64encode(json.dumps(body,sort_keys=True,separators=(",",":")).encode()).decode()
        r=self.client.put(self._url(key),headers=self.headers,json={
            "branch":BRANCH,"message":"Telegram delivery receipt: "+key,"content":content})
        if r.status_code==201:
            return True
        if r.status_code in (409,422):
            existing=self.client.get(self._url(key),headers=self.headers,params={"ref":BRANCH})
            if existing.status_code==200:
                return False
        raise RuntimeError("RECEIPT_CREATE_FAILED")

    def claim(self,day,kind):
        return self._create(day+"/"+kind+".claim.json",{"status":"CLAIMED","day":day,"kind":kind})

    def receipt(self,day,kind,status):
        if status not in ("SENT","UNCERTAIN"):
            raise ValueError("RECEIPT_STATUS")
        if not self._create(day+"/"+kind+".receipt.json",{"status":status,"day":day,"kind":kind}):
            raise RuntimeError("RECEIPT_ALREADY_EXISTS")


def deliver(client,ledger,token,chat,day,counts,*,pilot=False):
    if not counts["matches"]:
        return "NO_RECORDS"
    kind="pilot-summary" if pilot else "daily-summary"
    check_group(client,token,chat)
    if not ledger.claim(day,kind):
        return "DEDUPED_OR_UNCERTAIN"
    try:
        r=call(client,token,"sendMessage",{"chat_id":chat,"text":summary(counts,day,pilot=pilot),"protect_content":True})
        if str(r.get("chat",{}).get("id"))!=chat or not r.get("message_id"):
            raise ValueError("DELIVERY_UNCERTAIN")
    except Exception:
        ledger.receipt(day,kind,"UNCERTAIN")
        return "UNCERTAIN"
    ledger.receipt(day,kind,"SENT")
    return "SENT"


def scheduled_day(now):
    local=now.astimezone(IST)
    if (local.hour,local.minute)>=(23,55):
        return local.date().isoformat()
    if local.hour<2:
        return (local.date()-timedelta(days=1)).isoformat()
    return None


def main():
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("--day")
    parser.add_argument("--pilot",action="store_true")
    parser.add_argument("--send",action="store_true")
    args=parser.parse_args()
    now=datetime.now(timezone.utc)
    due=scheduled_day(now)
    day=args.day or (due if args.send and not args.pilot else now.astimezone(IST).date().isoformat())
    if args.send and (os.getenv("TELEGRAM_CLOUD_ENABLED")!="1" or os.getenv("GITHUB_REPOSITORY")!=REPO):
        raise SystemExit("CLOUD_SEND_NOT_ENABLED")
    if args.send and not args.pilot:
        # Late scheduled runs may report the preceding day up to 02:00 Istanbul.
        if due is None or day!=due:
            print("DAILY_REPORT_NOT_DUE")
            return
    logging.getLogger("httpx").setLevel(logging.CRITICAL)
    logging.getLogger("httpcore").setLevel(logging.CRITICAL)
    try:
        with httpx.Client(timeout=45,follow_redirects=False,trust_env=False) as client:
            with client.stream("GET",URL) as response:
                response.raise_for_status()
                raw=bytearray()
                for chunk in response.iter_bytes():
                    raw.extend(chunk)
                    if len(raw)>4_000_000:
                        raise ValueError("API_BYTE_LIMIT")
            counts=aggregate(json.loads(raw),day)
            status="PREVIEW_ONLY"
            if args.send:
                status=deliver(client,GitHubReceipts(client,os.getenv("GITHUB_TOKEN","")),
                    os.environ["TELEGRAM_BOT_TOKEN"],os.environ["TELEGRAM_CHAT_ID"],day,counts,pilot=args.pilot)
            print(json.dumps(dict(day=day,counts=counts,delivery=status,coupon_delivery="BLOCKED_NON_PUBLISHABLE",r2_put=0)))
            if status=="UNCERTAIN":
                raise SystemExit("DELIVERY_UNCERTAIN_CHECK_GROUP")
    except SystemExit:
        raise
    except Exception:
        raise SystemExit("CLOUD_SUMMARY_STOPPED_CHECK_CONFIGURATION") from None


if __name__=="__main__":
    main()
