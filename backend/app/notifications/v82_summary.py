"""Isolated operational Telegram summary. No real network or production ledger.

Experimental prediction and coupon selections are not published by this module.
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


def send_rehearsal(ledger, transport, *, day, text):
    if not isinstance(transport,httpx.MockTransport) or not isinstance(ledger,IsolatedLedger):
        raise PermissionError("ISOLATED_ONLY")
    if date.fromisoformat(day).isoformat()!=day or not 0<len(text)<=4096:
        raise ValueError("MESSAGE")
    key=sha256(("daily-summary:"+day).encode()).hexdigest()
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
