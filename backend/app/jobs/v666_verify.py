"""Offline readback of a V6.6.6 rehearsal, including numerical forecast replay."""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path

import pyarrow.parquet as pq

from app.analysis.v66_archive_forecast import build_forecast
from app.jobs.v666_preflight import verified_local
from app.storage.r2_daily import instant
from app.storage.r2_persistent_store import PersistentObjectStore
from app.storage.r2_prediction_ledger import read
from local_archive import PIN


def checked(path):
    data = path.read_bytes()
    if sha256(data).hexdigest() != path.with_suffix(path.suffix + ".sha256").read_text().strip():
        raise ValueError("READBACK_HASH")
    return data


def verify(root, archive_root):
    report = json.loads(checked(root / "report.json"))
    history, _ = verified_local(archive_root)
    store = PersistentObjectStore(root)
    planned = {}
    for item in report["plan"]["files"]:
        prefix = "v666/isolated/" + item["sha256"] + "/"
        name = item["key"].removeprefix(prefix)
        path = (root / name).resolve()
        if name == item["key"] or not path.is_relative_to(root.resolve()) or name in planned:
            raise ValueError("PLAN_PATH")
        data = checked(path)
        if sha256(data).hexdigest() != item["sha256"] or len(data) != item["size_bytes"]:
            raise ValueError("PLAN_INTEGRITY")
        planned[name] = path
    matches = {}
    for day in report["days"]:
        base = "daily/" + day["day"]
        rows = json.loads(checked(planned[base+".json"]))["matches"]
        table = pq.read_table(planned[base+".parquet"])
        if table.num_rows != day["matches"] or len(rows) != table.num_rows:
            raise ValueError("DAY_COUNT")
        for row, archived in zip(rows, table.to_pylist()):
            if row["id"] in matches or any(row[k] != v for k, v in archived.items()):
                raise ValueError("DAY_CONFLICT")
            matches[row["id"]] = row
    count = 0
    for name in planned:
        if not name.startswith("predictions/"):
            continue
        saved = json.loads(checked(planned[name]))
        p = saved["payload"]
        mid = p["match_id"]
        if saved != read(store, "prediction", mid) or name != f"predictions/{mid}.json":
            raise ValueError("LEDGER_CONFLICT")
        evidence = p["forecast"]["bulletin_sha256"]
        bulletin = json.loads(checked(planned[f"evidence/{evidence}.json"]))
        fixture, = [r for r in bulletin["matches"] if r["id"] == mid]
        if any(fixture[k] != matches[mid][k] for k in
               ("home_provider_team_id", "away_provider_team_id", "kickoff_time", "league_id")):
            raise ValueError("EVIDENCE_IDENTITY")
        replay = build_forecast(fixture, history.values(), PIN, bulletin, now=instant(p["created_at"]))
        if replay is None or replay["output"] != p["forecast"]["output"] or replay["teams"] != p["forecast"]["teams"]:
            raise ValueError("NUMERIC_REPLAY")
        count += 1
    if count != sum(d["predictions"] for d in report["days"]):
        raise ValueError("PREDICTION_COUNT")
    return dict(verified_files=len(planned), unique_matches=len(matches), replayed=count)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--archive-root", type=Path, required=True)
    parser.add_argument("--store-root", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(verify(args.store_root, args.archive_root)))
