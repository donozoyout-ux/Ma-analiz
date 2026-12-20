"""V10.8 read-only post-upload verification of the appended archive package."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from scripts.v108_archive_append import BUCKET, r2_client
from app.archive.versioned_archive import PREFIX, Archive

OLD_PIN = "fa8bed7ce653704d27a7f459d58debf2ccd61042269575ccb58a39ec9acdfe82"
NEW_PIN = "eb803e16bb2e4d95cfb4a1fd8c6f78487017b70944ec7e8082a89998cd624905"
WANT = {"642951", "209675", "601318", "224836", "215670", "210208", "210557"}


def main():
    global OLD_PIN, NEW_PIN
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--old-pin", default=OLD_PIN)
    parser.add_argument("--new-pin", default=NEW_PIN)
    parser.add_argument("--expect-old-rows", type=int, default=6339)
    parser.add_argument("--expect-new-rows", type=int, default=6412)
    args = parser.parse_args()
    OLD_PIN, NEW_PIN = args.old_pin, args.new_pin
    client = r2_client()
    out = {}
    try:
        raw = client.get_object(Bucket=BUCKET, Key=f"{PREFIX}{NEW_PIN}.json")["Body"].read()
        out["new_manifest_sha_ok"] = sha256(raw).hexdigest() == NEW_PIN
        manifest = json.loads(raw)
        out["new_rows"] = manifest["rows"]
        out["new_parts"] = len(manifest["parts"])
        old = client.get_object(Bucket=BUCKET, Key=f"{PREFIX}{OLD_PIN}.json")["Body"].read()
        out["old_manifest_intact"] = sha256(old).hexdigest() == OLD_PIN
        out["old_rows"] = json.loads(old)["rows"]
        checks = []
        for part in manifest["parts"]:
            info = client.head_object(Bucket=BUCKET, Key=part["key"])
            body = client.get_object(Bucket=BUCKET, Key=part["key"])["Body"].read()
            checks.append(sha256(body).hexdigest() == part["sha256"]
                          and len(body) == part["bytes"] == info["ContentLength"])
        out["all_parts_verify"] = all(checks) and len(checks) == len(manifest["parts"])
        arch = Archive(lambda key: client.get_object(Bucket=BUCKET, Key=key)["Body"].read(), NEW_PIN)
        found = {}
        for i, part in enumerate(arch.parts):
            if part["season"] != "2026-2027":
                continue
            for row in arch.partition(i):
                mid = str(row["provider_match_id"])
                if mid in WANT:
                    found[mid] = {"league": part["league"], "score": [row["home_score"], row["away_score"]],
                                  "corners": row["home_corners"] is not None, "status": row["status"]}
        out["spot_check"] = found
        out["spot_check_complete"] = WANT <= set(found)
        counts = {p["league"]: p["rows"] for p in manifest["parts"] if p["season"] == "2026-2027"}
        out["counts_2026_27"] = counts
        out["counts_total_2026_27"] = sum(counts.values())
    finally:
        client.close()
    print(json.dumps(out, indent=1))
    ok = (out["new_manifest_sha_ok"] and out["old_manifest_intact"] and out["all_parts_verify"]
          and out["spot_check_complete"] and out["new_rows"] == args.expect_new_rows
          and out["old_rows"] == args.expect_old_rows)
    print("VERIFY", "PASS" if ok else "FAIL")
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
