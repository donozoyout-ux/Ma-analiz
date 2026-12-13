"""Offline, non-publishing settlement rehearsal for three reviewed December fixtures."""
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

from app.analysis.v6610_learning import evaluate
from app.jobs.v6610_daily import read_file, snapshot
from app.storage.r2 import InMemoryObjectStore
from app.storage.r2_daily import instant
from app.storage.r2_prediction_ledger import digest, settle, write
from app.archive.versioned_archive import require

# Event-specific identity evidence only. Not global aliases.
REVIEW = {
    "401878745": ("eng.1", "en.pl", (5, 20), ("331", "368")),
    "401878741": ("eng.1", "en.pl", (7, 15), ("366", "393")),
    "401875007": ("ita.1", "it.1", (70, 65), ("112", "104")),
}


def replay(state, folder, now):
    state = deepcopy(state)
    ledger = InMemoryObjectStore()
    day = "2026-12-13"
    rows = state["days"][day]
    snapshot(folder, day, rows)
    evidence = {}
    for event_id, (competition, league, pair, other_pair) in REVIEW.items():
        raw = (folder / (competition+".json")).read_bytes()
        detail = (folder / (event_id+".json")).read_bytes()
        doc = json.loads(detail)
        event, = [e for e in json.loads(raw)["events"] if e["id"] == event_id]
        require(event["status"]["type"]["completed"] and doc["header"]["id"] == event_id)
        teams = sorted(event["competitions"][0]["competitors"], key=lambda c:c["homeAway"] != "home")
        require(tuple(t["id"] for t in teams) == other_pair)
        row, = [r for r in rows if r["league_id"] == league and r["status"] == "FINISHED"
                and (r["home_provider_team_id"],r["away_provider_team_id"]) == pair
                and instant(r["kickoff_time"]) == instant(event["date"])]
        require(row["score"] == [int(t["score"]) for t in teams])
        require([t["team"]["displayName"] for t in teams] == [row["home_team"], row["away_team"]])
        stats = {t["team"]["id"]:{s["name"]:s["displayValue"] for s in t["statistics"]}
                 for t in doc["boxscore"]["teams"]}
        mid = row["id"]
        saved = state["predictions"][mid]
        require(saved["sha256"] == digest(saved["payload"]))
        write(ledger,"prediction",saved["payload"])
        first = dict(source="Bzzoiro", observed_at=row["source_observed_at"], score=row["score"], sha256=digest(row))
        second = dict(source="ESPN", observed_at=now.isoformat(), score=row["score"], sha256=sha256(raw+detail).hexdigest())
        outcome = dict(match_id=mid, league=league, home_team=row["home_team"], away_team=row["away_team"],
                       day=day,status="FINAL",regulation_verified=True,observed_at=now.isoformat(),
                       score=row["score"],source_receipts=[first,second])
        for field, key in [("corners","wonCorners"),("yellow_cards","yellowCards"),("red_cards","redCards")]:
            values = [int(stats[i][key]) for i in other_pair]
            require(row[field] == values and instant(row["kickoff_time"]) < instant(row["technical_observed_at"]) <= now)
            outcome[field] = first[field] = second[field] = values
        receipt = settle(ledger,mid,outcome,now=now)[1]
        require(settle(ledger,mid,outcome,now=now)[1] == receipt)
        state["settlements"][mid] = receipt
        state.setdefault("outcomes",{})[mid] = outcome
        evidence[mid] = receipt["payload"]["actual"]
    return dict(publishable=False,verified=evidence,
                markets=evaluate(state,now,7)["analysis_markets"])


if __name__ == "__main__":
    print(json.dumps(replay(read_file(Path(sys.argv[1])),Path(sys.argv[2]),datetime.now(timezone.utc))))
