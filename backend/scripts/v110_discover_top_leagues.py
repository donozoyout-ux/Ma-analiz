"""V110 read-only discovery phase 2: seasons + near-term activity for the
European top-division expansion candidates (from V110_league_catalog.json).

For each candidate league: list_seasons (2026/2025/2024 start years) and one
list_events over today..+7d to see whether the league actually has upcoming
fixtures right now. ~2 GETs per league; no writes elsewhere.
"""
from __future__ import annotations

from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path
import sys

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.providers.bzzoiro import BzzoiroProvider
from app.storage.r2_daily import IST
from datetime import datetime

OUT = BACKEND.parent / "reports" / "V110_top_league_discovery.json"

#: our key -> (bzzoiro league id, country, catalog name)
CANDIDATES = {
    "at.1": ("96", "Austria", "Austrian Bundesliga"),
    "cz.1": ("99", "Czech Republic", "Czech First League"),
    "dk.1": ("84", "Denmark", "Danish Superliga"),
    "fi.1": ("55", "Finland", "Veikkausliiga"),
    "pl.1": ("25", "Poland", "Ekstraklasa"),
    "ro.1": ("23", "Romania", "Superliga"),
    "sk.1": ("109", "Slovakia", "Niké liga"),
    "se.1": ("26", "Sweden", "Allsvenskan"),
    "ch.1": ("15", "Switzerland", "Super League"),
    "no.1": ("54", "Norway", "Eliteserien"),
    "bg.1": ("22", "Bulgaria", "Parva Liga"),
    # second tiers of the biggest nations, for the "complete all leagues" ask
    "it.2": ("100", "Italy", "Serie B"),
    "fr.2": ("89", "France", "Ligue 2"),
    "nl.2": ("108", "Netherlands", "Eerste Divisie"),
    "pt.2": ("88", "Portugal", "Liga Portugal 2"),
    "es.2": ("38", "Spain", "Segunda División"),
    "tr.2": ("107", "Turkey", "Trendyol 1. Lig"),
    "sco.2": ("130", "Scotland", "Scottish Championship"),
}


def main():
    today = datetime.now(IST).date()
    provider = BzzoiroProvider(cache_dir=BACKEND / ".cache" / "bzzoiro_v110_discover")
    out = {"generated_for": today.isoformat(), "leagues": {}}
    try:
        for key, (league_id, country, name) in CANDIDATES.items():
            entry = {"league_id": league_id, "country": country, "catalog_name": name}
            try:
                seasons = provider.list_seasons(league_id)
                entry["seasons"] = {str(s.get("year")): str(s.get("id"))
                                    for s in seasons if s.get("year") in (2026, 2025, 2024)}
                entry["season_names"] = [(s.get("year"), s.get("name")) for s in seasons[:4]]
            except Exception as exc:
                entry["seasons_error"] = type(exc).__name__
                out["leagues"][key] = entry
                print(key, "SEASONS FAIL", type(exc).__name__)
                continue
            season_2026 = entry["seasons"].get("2026")
            if season_2026:
                try:
                    page = provider.list_events(league_id=league_id, season_id=season_2026,
                                                date_from=today - timedelta(days=1),
                                                date_to=today + timedelta(days=7), limit=200)
                    results = page.get("results", [])
                    entry["upcoming_7d"] = len(results)
                    entry["sample"] = [(r.get("home_team"), r.get("away_team"),
                                        str(r.get("event_date"))[:10]) for r in results[:3]]
                except Exception as exc:
                    entry["events_error"] = type(exc).__name__
            else:
                entry["upcoming_7d"] = None
                entry["note"] = "NO_2026_SEASON"
            out["leagues"][key] = entry
            print(key, entry.get("seasons"), "upcoming:", entry.get("upcoming_7d"),
                  entry.get("note", ""))
    finally:
        provider.close()
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("WROTE", OUT, "sha256", sha256(OUT.read_bytes()).hexdigest()[:16])


if __name__ == "__main__":
    main()
