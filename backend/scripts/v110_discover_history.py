"""V110 read-only discovery phase 3: historical season ids for the expansion.

list_seasons for each of the 18 V110 leagues; records the start years 2021-2026
(2026 == 2026-2027) exactly like the V10.9 discovery, so the historical
registry and the collector can be filled from verified provider data.
One GET per league; no writes elsewhere.
"""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import sys

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.archive.bzzoiro_reader import BZZOIRO_V110_LEAGUE_IDS
from app.providers.bzzoiro import BzzoiroProvider

OUT = BACKEND.parent / "reports" / "V110_historical_seasons.json"
YEARS = (2021, 2022, 2023, 2024, 2025, 2026)


def main():
    provider = BzzoiroProvider(cache_dir=BACKEND / ".cache" / "bzzoiro_v110_discover")
    out = {}
    try:
        for key, league_id in sorted(BZZOIRO_V110_LEAGUE_IDS.items()):
            entry = {"league_id": league_id}
            try:
                seasons = provider.list_seasons(league_id)
                entry["years"] = {str(s.get("year")): str(s.get("id"))
                                  for s in seasons if s.get("year") in YEARS}
                entry["all_seasons"] = [(s.get("year"), s.get("name"), str(s.get("id")))
                                        for s in seasons]
            except Exception as exc:
                entry["error"] = type(exc).__name__
            out[key] = entry
            missing = [y for y in YEARS if str(y) not in entry.get("years", {})]
            print(key, league_id, "years:", sorted(entry.get("years", {})),
                  "missing:", missing or "-", flush=True)
    finally:
        provider.close()
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("WROTE", OUT, "sha256", sha256(OUT.read_bytes()).hexdigest()[:16])


if __name__ == "__main__":
    main()
