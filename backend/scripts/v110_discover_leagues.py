"""V110 read-only discovery phase 1: full Bzzoiro league catalog.

Dumps every league (id, name, country) to reports/V110_league_catalog.json so
the European top-division expansion can be matched against real provider data
instead of guessed name patterns. One GET; no writes elsewhere.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.providers.bzzoiro import BzzoiroProvider

OUT = BACKEND.parent / "reports" / "V110_league_catalog.json"


def main():
    provider = BzzoiroProvider(cache_dir=BACKEND / ".cache" / "bzzoiro_v110_discover")
    try:
        leagues = provider.list_leagues()
    finally:
        provider.close()
    catalog = sorted(
        ({"id": str(m.get("id")), "name": (m.get("name") or "").strip(),
          "country": (m.get("country") or "").strip()} for m in leagues),
        key=lambda m: (m["country"], m["name"]),
    )
    OUT.write_text(json.dumps({"count": len(catalog), "leagues": catalog},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print("WROTE", OUT, "leagues:", len(catalog))
    countries = sorted({m["country"] for m in catalog})
    print("COUNTRIES:", len(countries))
    print(", ".join(countries))


if __name__ == "__main__":
    main()
