"""Inventory legacy prediction files without performing a transfer."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from app.jobs import v6_prediction_ledger as ledger
from app.providers.result_sources import utc


def plan(root: Path):
    entries = []
    markets = Counter()
    seen = set()
    for file in sorted((root / "predictions").glob("*.json")):
        raw = file.read_bytes()
        envelope = ledger.read_entry(file, "prediction")
        item = envelope["payload"]
        captured, kickoff = (utc(item[key]) for key in ("captured_at", "kickoff"))
        if sha256(file.read_bytes()).digest() != sha256(raw).digest():
            raise ValueError("LEGACY_FILE_CHANGED")
        fixture = item["fixture_id"]
        if captured is None or kickoff is None or captured >= kickoff or file.stem != ledger.key_for(fixture) or fixture in seen:
            raise ValueError("LEGACY_IDENTITY_OR_CHRONOLOGY")
        seen.add(fixture)
        if not item["predictions"]:
            raise ValueError("LEGACY_EMPTY_PREDICTION")
        for market, value in item["predictions"].items():
            ledger.validate_probs(market, value["probabilities"])
            markets[market] += 1
        entries.append({"file": file.name, "bytes": len(raw), "file_sha256": sha256(raw).hexdigest(),
                        "payload_sha256": envelope["sha256"], "fixture_id": fixture,
                        "captured_at": item["captured_at"], "kickoff": item["kickoff"],
                        "evidence": item["evidence"], "publishable": False})
    if not entries:
        raise ValueError("LEGACY_LEDGER_EMPTY")
    summary = ledger.report(root)
    return {"status": "DRY_RUN", "records": len(entries), "settled": summary["settled"],
            "market_counts": dict(markets), "manifest_sha256": sha256(ledger.canonical(entries)).hexdigest(),
            "entries": entries}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(plan(args.root), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
