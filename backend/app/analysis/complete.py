"""Read the original forecast and derive additional markets without refitting."""
from datetime import date, datetime, timezone
from hashlib import sha256
from math import factorial, exp
from pathlib import Path
import json
import os
from uuid import UUID

from app.analysis.local_model_selection import technical_candidates, distribution
from app.storage.r2_daily import canonical, instant


def grid(a, b):
    a, b = [min(6., max(.05, x)) for x in (a, b)]
    weights = {(i, j): a**i * b**j / factorial(i) / factorial(j)
               for i in range(21) for j in range(21)}
    total = sum(weights.values())
    return {k: v/total for k, v in weights.items()}


def analyse(row, saved, rows, manifest):
    from local_archive import PIN
    from app.storage.v6610 import HISTORY_SHA
    p = saved["payload"]
    f = p["forecast"]
    cutoff = instant(p["created_at"])
    if (p["match_id"] != row["id"] or p["league"] != row["league_id"]
            or p["day"] != row["date"] or instant(p["kickoff"]) != instant(row["kickoff_time"])
            or cutoff >= instant(p["kickoff"]) or manifest != HISTORY_SHA
            or f["archive_sha256"] not in (PIN, HISTORY_SHA)
            or saved["publishable"] is not False or f["publishable"] is not False
            or sha256(canonical(p)).hexdigest() != saved["sha256"]):
        return None
    day = date.fromisoformat(p["day"])
    history, elo, past = {}, {}, []
    for i, side in enumerate(("home", "away")):
        team = f["teams"][i]
        if str(row[side+"_provider_team_id"]) != team["id"] or p[side+"_team"] != row[side+"_team"]:
            return None
        elo[i] = team["elo"]
        sample = []
        for r in rows:
            if (r["league"] != p["league"] or r["date"] >= p["day"] or not r["observed_at"]
                    or not r["kickoff_utc"] < r["observed_at"] <= cutoff or r["status"] != "FINISHED"):
                continue
            for pos, name in enumerate(("home", "away")):
                if str(r[name+"_provider_team_id"]) == team["id"]:
                    sample.append((date.fromisoformat(r["date"]), str(r["provider_match_id"]), pos, r))
        sample.sort(key=lambda x: x[:2])
        past.append(sample)
        history[i] = [(d, r["regulation"][pos], r["regulation"][1-pos], pos == 0, 1500)
                      for d, _, pos, r in sample[-20:]]
    # ELO_POISSON uses unweighted 20-game means. Retain the exact frozen
    # aggregates even when the R2 archive has a different historical scope.
    h, v = [team["form"]["20"] for team in f["teams"]]
    counts = [h["played"], v["played"]]
    if min(counts) < 5 or counts != f["team_samples"]:
        return None
    ratio = exp(max(-.45, min(.45, (elo[0]-elo[1]+60)/800)))
    a = (h["goals_for"]/counts[0]+v["goals_against"]/counts[1])*ratio/2
    b = (v["goals_for"]/counts[1]+h["goals_against"]/counts[0])/ratio/2
    original = f["output"]
    if any(abs(x-y) > 1e-8 for x, y in zip(distribution(a, b)["1X2"], original["1X2"])):
        raise ValueError("REPLAY_CONFLICT")
    for key in ("OVER_2_5", "BTTS"):
        if abs(distribution(a, b)[key] - original[key][1]) > 1e-8:
            raise ValueError("GOAL_REPLAY_CONFLICT")
    scores = grid(a, b)
    cards = []


    def add(key, title, labels, values, sizes=counts, model="Elo + Poisson"):
        cards.append(dict(key=key, title=title, labels=labels, values=values, samples=sizes, model=model))

    add("1x2", "Maç sonucu", ["1", "X", "2"], original["1X2"])
    for line in (1, 2, 3):
        under = sum(v for k, v in scores.items() if sum(k) <= line)
        add(f"o{line}5", f"Gol · {line},5", ["Alt", "Üst"],
            original["OVER_2_5"] if line == 2 else [under, 1-under])
    add("btts", "Karşılıklı gol", ["Yok", "Var"], original["BTTS"])
    top = sorted(scores, key=scores.get, reverse=True)[:5]
    add("scores", "Muhtemel skorlar", [f"{x}–{y}" for x, y in top]+["Diğer"],
        [scores[k] for k in top]+[1-sum(scores[k] for k in top)])
    home = sum(v for (i, j), v in scores.items() if i-j >= 2)
    add("asian", "Asya handikapı", ["Ev −1,5", "Dep +1,5"], [home, 1-home])
    for field, line, label, side in [
        ("corners", 9, "Toplam korner", None), ("corners", 4, "Ev korner", 0),
        ("corners", 4, "Deplasman korner", 1), ("first_half_corners", 4, "İlk yarı korner", None),
        ("yellow_cards", 3, "Sarı kart", None), ("red_cards", 0, "Kırmızı kart", None)
    ]:
        samples = []
        for i, games in enumerate(past):
            values = []
            for d, _, pos, r in games:
                pair = r.get(field)
                if (pair and all(type(x) is int and x >= 0 for x in pair)
                        and r["technical_observed_at"] and r["kickoff_utc"] < r["technical_observed_at"] <= cutoff):
                    values.append((d, sum(pair) if side is None else pair[pos if side == i else 1-pos]))
            samples.append(values[-20:])
        candidate = technical_candidates(*samples, line, day)
        probs = None
        if candidate:
            over = candidate["NEG_BINOM_RECENCY"]
            probs = original.get(f"{field.upper()}_OVER_{line}.5", [1-over, over])
            if abs(probs[1]-over) > 1e-8:
                # Do not attach R2 sample counts to a different historic estimate.
                probs = [1-over, over]
        add(field+str(side), f"{label} · {line},5", ["Alt", "Üst"], probs,
            list(map(len, samples)), "Negatif binom")
    notes = []
    for i, side in enumerate(("home", "away")):
        games = history[i][-5:]
        goals, conceded = (sum(g[n] for g in games) for n in (1, 2))
        verdict = ("Hücum üretimi öne çıkıyor." if goals > conceded else
                   "Savunmada açık veriyor." if conceded > goals else "Gol dengesi eşit.")
        notes.append(f"{p[side+'_team']} son beş maçta {goals} gol attı, {conceded} gol yedi. {verdict}")
    return dict(cards=cards, notes=notes, elo=list(elo.values()), original=saved["sha256"],
                kickoff=p["kickoff"], match_id=row["id"], publishable=False)


def record(result, now, root, *, capture=False):
    path = root / (str(UUID(result["match_id"]))+"-"+result["original"]+".json")
    if capture and not path.exists() and now < instant(result["kickoff"]):
        root.mkdir(parents=True, exist_ok=True)
        payload = dict(result, created_at=now.isoformat())
        try:
            with path.open("xb") as out:
                out.write(canonical(dict(payload=payload, sha256=sha256(canonical(payload)).hexdigest())))
                out.flush()
                os.fsync(out.fileno())
        except FileExistsError:
            pass
    if not path.exists():
        return None
    doc = json.loads(path.read_bytes())
    saved = doc["payload"]
    if (sha256(canonical(saved)).hexdigest() != doc["sha256"]
            or instant(saved["created_at"]) >= instant(result["kickoff"])
            or saved != dict(result, created_at=saved["created_at"])):
        raise ValueError("ANALYSIS_CONFLICT")
    return saved


def resolve(row, saved, rows, manifest, *, capture=False, directory=None):
    if not saved or row["status"] in {"POSTPONED", "UNCONFIRMED", "CANCELLED", "REPLACED"}:
        return None
    result = analyse(row, saved, rows, manifest)
    if not result:
        return None
    root = directory or (Path(os.environ.get("LOCALAPPDATA", Path.home())) / "MacAnaliz" / "v67")
    stored = record(result, datetime.now(timezone.utc), root, capture=capture and
                  row["status"] in {"NOT_STARTED", "SCHEDULED"} and row.get("score") is None)

    if stored:
        output = saved["payload"]["forecast"]["output"]
        for card in stored["cards"]:
            key = {"cornersNone": "CORNERS_OVER_9.5", "yellow_cardsNone": "YELLOW_CARDS_OVER_3.5",
                   "red_cardsNone": "RED_CARDS_OVER_0.5"}.get(card["key"])
            if key and key in output and output[key] != card["values"]:
                card["prior"] = output[key]
    return stored
