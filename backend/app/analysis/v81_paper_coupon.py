"""Private paper simulation candidate from existing frozen match predictions.

No model training, stakes, provider queries, publication or R2 writes.
The caller must supply verified signed-state data. Quotes are unavailable here;
the UI has a separate validated observation feed.
"""
from datetime import date
from app.storage.r2_daily import IST, instant
from app.storage.r2_prediction_ledger import MARKETS, digest, validate_probabilities

LABELS = {
    "1X2": ("Maç sonucu", ("1", "X", "2")),
    "OVER_2_5": ("2,5 gol", ("Alt", "Üst")),
    "BTTS": ("Karşılıklı gol", ("Yok", "Var")),
    "CORNERS_OVER_9.5": ("9,5 korner", ("Alt", "Üst")),
    "YELLOW_CARDS_OVER_3.5": ("3,5 sarı kart", ("Alt", "Üst")),
    "RED_CARDS_OVER_0.5": ("0,5 kırmızı kart", ("Alt", "Üst")),
}


def daily_coupon(state, now, day, *, size=3, market="1X2"):
    if date.fromisoformat(day).isoformat()!=day or day!=now.astimezone(IST).date().isoformat():
        raise ValueError("COUPON_DAY")
    if type(size) is not int or not 2<=size<=5 or market not in MARKETS:
        raise ValueError("COUPON_SCOPE")
    rows=state["days"].get(day,[])
    if len({r["id"] for r in rows})!=len(rows):
        raise ValueError("DUPLICATE_MATCH")
    legs=[]
    for r in rows:
        mid=r["id"]
        saved=state["predictions"].get(mid)
        if (not saved or r["league_id"]=="tr.1" or r.get("schedule_conflict")
                or mid in state.get("schedule_changes",{})
                or r["status"] not in ("NOT_STARTED","SCHEDULED","TIMED","UPCOMING")
                or r.get("live_score_status") or r.get("score") is not None):
            continue
        p=saved["payload"]
        f=p["forecast"]
        if (saved.get("publishable") is not False or f.get("publishable") is not False
                or saved["sha256"]!=digest(p) or p["match_id"]!=mid or p["day"]!=day
                or p["league"]!=r["league_id"] or any(p[k]!=r[k] for k in ("home_team","away_team"))
                or instant(p["kickoff"])!=instant(r["kickoff_time"])
                or not instant(p["created_at"])<=now<instant(p["kickoff"])):
            continue
        validate_probabilities(f["output"])
        values=f["output"].get(market)
        if not values:
            continue
        pick=max(range(len(values)),key=values.__getitem__)
        legs.append(dict(match_id=mid,home_team=p["home_team"],away_team=p["away_team"],
            league=p["league"],kickoff=p["kickoff"],prediction_sha256=saved["sha256"],
            market=market,selection=LABELS[market][1][pick],probability=values[pick],odds=None))
    # Chronological sample, not a ranking of profitable or safe wagers.
    legs.sort(key=lambda l:(instant(l["kickoff"]),l["match_id"]))
    legs=legs[:size]
    if len(legs)<2:
        return None
    payload=dict(day=day,created_at=now.isoformat(),market=market,legs=legs,
                 total_odds=None,publishable=False,paper=True,selection_method="CHRONOLOGICAL_SAMPLE")
    return dict(payload=payload,sha256=digest(payload))


def coupon_message(record):
    p=record["payload"]
    if (digest(p)!=record["sha256"] or p.get("paper") is not True
            or p.get("publishable") is not False or not 2<=len(p["legs"])<=5):
        raise ValueError("COUPON_INTEGRITY")
    lines=[f"MAÇ ANALİSTİ | Sanal kupon örneği | {p['day']}",
           f"Kayıt: {record['sha256'][:12]} · {len(p['legs'])} maç"]
    for i,l in enumerate(p["legs"],1):
        time=instant(l["kickoff"]).astimezone(IST).strftime("%H:%M")
        lines.append(f"{i}. {l['home_team']} – {l['away_team']} ({time})\n"
                     f"   {LABELS[l['market']][0]}: {l['selection']} · Model %{100*l['probability']:.1f}")
    lines.extend(["Toplam oran: doğrulanmış piyasa verisi yok.",
                  "Sanal, deneysel örnek. Kazanç garantisi veya bahis önerisi değildir."])
    return "\n".join(lines)
