"""V10.8 read-only discovery: Bzzoiro league/season IDs for the expanded scope.

Bzzoiro season `year` is the integer start year (2026 == 2026-2027). League
names are matched with country-qualified candidates. No writes; ~12 GETs.
"""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import sys

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.providers.bzzoiro import BzzoiroProvider

OUT = BACKEND.parent / "reports" / "V10.8_season_discovery.json"
SEASON_YEAR = 2026  # Bzzoiro represents 2026-2027 as year=2026

#: key -> (country, accepted names)
WANTED = {
    "en.pl": ("England", {"premier league"}),
    "es.1": ("Spain", {"la liga", "laliga"}),
    "it.1": ("Italy", {"serie a"}),
    "de.bl1": ("Germany", {"bundesliga"}),
    "fr.1": ("France", {"ligue 1"}),
    "be.1": ("Belgium", {"pro league", "belgian pro league", "first league a"}),
    "tr.1": ("Turkey", {"super lig", "türk cellat super lig", "superlig", "suluk"}),
    "en.2": ("England", {"championship"}),
    "en.3": ("England", {"league one", "league 1", "first league"}),
    "en.4": ("England", {"league two", "league 2", "second league"}),
    "de.2": ("Germany", {"2. bundesliga"}),
    "nl.1": ("Netherlands", {"eredivisie"}),
    "pt.1": ("Portugal", {"liga portugal betclic", "liga portugal", "primeira lig", "primeira liga"}),
    "sco.1": ("Scotland", {"scottish premiership", "premiership"}),
    "gr.1": ("Greece", {"stoiximan super league", "super league greece", "greek super league", "superleague greece"}),
}


#: Existing production mappings to cross-verify (league -> bzzoiro league id).
KNOWN_IDS = {"en.pl": "1", "es.1": "3", "it.1": "4", "de.bl1": "5",
             "fr.1": "6", "be.1": "14", "tr.1": "11"}
KNOWN_SEASONS = {"en.pl": "1058", "es.1": "1307", "it.1": "1375", "de.bl1": "1091",
                 "fr.1": "1311", "be.1": "1327", "tr.1": "1539"}


def main():
    provider = BzzoiroProvider(cache_dir=BACKEND / ".cache" / "bzzoiro_v108_discover")
    out = {}
    try:
        leagues = provider.list_leagues()
        out["leagues_listed"] = len(leagues)
        for key, known_id in KNOWN_IDS.items():
            seasons = provider.list_seasons(known_id)
            hit = [s for s in seasons if s.get("year") == SEASON_YEAR]
            found = str(hit[0]["id"]) if hit else None
            out[f"verify:{key}"] = {"league_id": known_id,
                                    "season_id_found": found,
                                    "season_id_mapped": KNOWN_SEASONS[key],
                                    "match": found == KNOWN_SEASONS[key]}
        for key, (country, names) in WANTED.items():
            candidates = []
            for item in leagues:
                name = (item.get("name") or "").strip().casefold()
                item_country = (item.get("country") or "").strip().casefold()
                if name in names and (country.casefold() in item_country or not item_country):
                    candidates.append(item)
            entry = {"candidates": [{"id": m.get("id"), "name": m.get("name"),
                                     "country": m.get("country")} for m in candidates[:6]]}
            if len(candidates) == 1:
                seasons = provider.list_seasons(str(candidates[0]["id"]))
                hit = [s for s in seasons if s.get("year") == SEASON_YEAR]
                entry["league_id"] = str(candidates[0]["id"])
                entry["season_id_2026_2027"] = str(hit[0]["id"]) if hit else None
                entry["season_names"] = [(s.get("year"), s.get("name"), s.get("id")) for s in seasons[:5]]
            else:
                entry["season_id_2026_2027"] = None
                entry["note"] = "AMBIGUOUS_OR_MISSING"
            out[key] = entry
    finally:
        provider.close()
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("WROTE", OUT, "sha256", sha256(OUT.read_bytes()).hexdigest()[:16])
    for key, entry in out.items():
        if key == "leagues_listed":
            continue
        if key.startswith("verify:"):
            print(key, entry)
            continue
        print(key, entry.get("league_id"), entry.get("season_id_2026_2027"),
              [c["name"] for c in entry.get("candidates", [])][:3], entry.get("note", ""))


if __name__ == "__main__":
    main()
