"""Isolated operational Telegram summary. No real network or production ledger.

Only mock sends are supported. No real publication of experimental forecasts.
"""
from hashlib import sha256
from datetime import date
import httpx

from app.analysis.v6610_learning import evaluate


def daily_summary(state, now, day):
    if date.fromisoformat(day).isoformat()!=day:
        raise ValueError("DAY")
    report=evaluate(state,now,90)
    records=report["records"]
    counts=dict(correct=0,incorrect=0,pending=0,insufficient=0)
    for mid,markets in records.items():
        if state["predictions"][mid]["payload"]["day"]!=day:
            continue
        for row in markets.values():
            counts[row["status"]]+=1
    n=counts["correct"]+counts["incorrect"]
    percent=f"%{100*counts['correct']/n:.2f}" if n else "hesaplanamadı"
    return (f"MAÇ ANALİSTİ | {day}\n"
            f"Değerlendirilen kayıt: {sum(counts.values())}\n"
            f"Kesin tutan: {counts['correct']} | Tutmayan: {counts['incorrect']}\n"
            f"Bekleyen: {counts['pending']} | Yetersiz: {counts['insufficient']}\n"
            f"Kesin isabet: {percent} (n={n})\n"
            "Deneysel istatistiksel değerlendirme; bahis önerisi değildir.")


class IsolatedLedger:
    def __init__(self, directory):
        self.directory=directory
        directory.mkdir(parents=True,exist_ok=True)
    def claim(self, key):
        try:
            with (self.directory/(key+".claim")).open("xb") as f:
                f.write(b"CLAIMED")
            return True
        except FileExistsError:
            return False
    def receipt(self,key,status):
        with (self.directory/(key+".receipt")).open("xb") as f:
            f.write(status.encode("ascii"))


def send_rehearsal(ledger, transport, *, day, text, kind='daily-summary'):
    if not isinstance(transport,httpx.MockTransport) or not isinstance(ledger,IsolatedLedger):
        raise PermissionError("ISOLATED_ONLY")
    if date.fromisoformat(day).isoformat()!=day or not 0<len(text)<=4096:
        raise ValueError("MESSAGE")
    if kind not in ("daily-summary","daily-coupon"):
        raise ValueError("MESSAGE_KIND")
    key=sha256((kind+":"+day).encode()).hexdigest()
    if not ledger.claim(key):
        return "DEDUPED_OR_UNCERTAIN"
    # Never retry an ambiguous response; an operator must reconcile it.
    try:
        with httpx.Client(transport=transport,timeout=10,follow_redirects=False) as client:
            result=client.post("https://api.telegram.org/botISOLATED/sendMessage",
                               json={"chat_id":"ISOLATED","text":text})
        result.raise_for_status()
        if result.json().get("ok") is not True:
            raise ValueError("TELEGRAM_REJECTED")
    except Exception:
        ledger.receipt(key,"UNCERTAIN")
        return "UNCERTAIN"
    ledger.receipt(key,"MOCK_SENT")
    return "MOCK_SENT"


def send_daily_coupon_rehearsal(ledger, transport, state, now, day):
    from app.analysis.v81_paper_coupon import daily_coupon, coupon_message
    from app.storage.r2_daily import canonical, instant
    import json

    if not isinstance(transport,httpx.MockTransport) or not isinstance(ledger,IsolatedLedger):
        raise PermissionError("ISOLATED_ONLY")
    if date.fromisoformat(day).isoformat()!=day:
        raise ValueError("DAY")
    path=ledger.directory/("coupon-"+day+".json")
    if not path.exists():
        record=daily_coupon(state,now,day)
        if record is None:
            return "NO_ELIGIBLE_COUPON"
        try:
            with path.open("xb") as stream:
                stream.write(canonical(record))
        except FileExistsError:
            pass
    record=json.loads(path.read_bytes())
    text=coupon_message(record)
    if record["payload"]["day"]!=day or any(instant(l["kickoff"])<=now for l in record["payload"]["legs"]):
        return "STALE_COUPON"
    # Recheck every frozen identity and prematch status before a send.
    rows={r["id"]:r for r in state["days"].get(day,[])}
    for leg in record["payload"]["legs"]:
        row=rows.get(leg["match_id"])
        pred=state["predictions"].get(leg["match_id"])
        if (not row or not pred or pred["sha256"]!=leg["prediction_sha256"]
                or row.get("schedule_conflict") or leg["match_id"] in state.get("schedule_changes",{})
                or row["status"] not in ("NOT_STARTED","SCHEDULED","TIMED","UPCOMING")
                or row.get("live_score_status") or row.get("score") is not None
                or instant(row["kickoff_time"])!=instant(leg["kickoff"])):
            return "STALE_COUPON"
    return send_rehearsal(ledger,transport,day=day,text=text,kind="daily-coupon")
