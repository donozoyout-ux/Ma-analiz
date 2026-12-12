"""Revision-pinned CC0 final evidence with source calendar-day precision."""
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
import json

from app.jobs.european_league_r2 import text_matches
from app.jobs.v511_inventory import pair
from app.providers.v6_daily import SourceFailure

ROOT = "https://raw.githubusercontent.com/openfootball"
JSON_REVISION = "3b8066e9c5825a84536185b8f11482cee3c7cb97"
SEASON = "2026-2027"
CC0 = "CC0-1.0"


@dataclass(frozen=True)
class Pin:
    path: str
    checksum: str
    first_final: date
    last_final: date
    title: str | None = None
    season: str = SEASON

    @property
    def url(self):
        return f"{ROOT}/{self.path}"


PINS = {
    "es.1": Pin(f"football.json/{JSON_REVISION}/2026-27/es.1.json",
                "4b1a9906e3f2b279a1f25497a38f2f58e21ec19ea726b882fa646da7c07bc0e0",
                date(2026, 8, 1), date(2026, 9, 20)),
    "it.1": Pin(f"football.json/{JSON_REVISION}/2026-27/it.1.json",
                "721a6c220fecb8208287e41401fa2fce652cd23765ce58a39bf98cdaa3d528ad",
                date(2026, 8, 1), date(2026, 9, 20)),
    "fr.1": Pin(f"football.json/{JSON_REVISION}/2026-27/fr.1.json",
                "f875275f835e378fc8c4e7d48c7a2f327e7d426237bd057fe652fd47f30b5a4f",
                date(2026, 8, 1), date(2026, 9, 20)),
    "pt.1": Pin(f"football.json/{JSON_REVISION}/2026-27/pt.1.json",
                "57cac2d6caab5a303d0b846ce523462b4571da10766a128ac0a5102bd0182e7e",
                date(2026, 8, 1), date(2026, 9, 20)),
    "be.1": Pin("belgium/1166d3c9c5725aec01e1bbeaa20f6467e39ddbb8/2026-27/be1.txt",
                "13b93b7f46b10757bce31a3e1e7814e5768dac8d625318c3ddecdfd71558a19f",
                date(2026, 8, 7), date(2026, 8, 7), "Belgium First Division A"),
    "sco.1": Pin("europe/63df627f3c87ce71708f016522ea236cf74332c3/scotland/2026-27_sco1.txt",
                 "e530a161d35f0101e2c5038426d25a88a32cf1ff4cfa0ef718cc0e4a04b14855",
                 date(2026, 7, 31), date(2026, 9, 20), "Scotland | Premiership"),
}


def parse(pin, league, content, first, last):
    if sha256(content).hexdigest() != pin.checksum:
        raise ValueError("OPENFOOTBALL_HASH_MISMATCH")
    rows = (text_matches(pin, content, title=pin.title, untimed_scores=league == "sco.1")
            if pin.title else json.loads(content)["matches"])
    if not isinstance(rows, list) or len(rows) > 600:
        raise ValueError("OPENFOOTBALL_ROWS")
    output = []
    for raw in rows:
        if not raw.get("date"):
            continue
        day = date.fromisoformat(raw["date"])
        if not first <= day <= last:
            continue
        scores = raw.get("score") or {}
        if not isinstance(scores, dict):
            continue  # The source also uses bare [0, 0] placeholders.
        full = pair(scores.get("ft"))
        if full is None or scores.get("et") is not None or scores.get("p") is not None:
            continue
        home, away = raw["team1"].strip(), raw["team2"].strip()
        if not home or not away:
            raise ValueError("OPENFOOTBALL_TEAMS")
        output.append(dict(source="openfootball", league=league, season=pin.season, home=home, away=away,
                           licence=CC0, source_date=day.isoformat(), score=list(full),
                           half_time=scores.get("ht") if pair(scores.get("ht")) else None,
                           url=pin.url, raw_sha256=pin.checksum, precision="CALENDAR_DATE", status="REPORTED_FINAL"))
    return output


def collect(sources, first, last):
    results, coverage = [], []
    for league, pin in PINS.items():
        entry = dict(source="openfootball", league=league, licence=CC0, last_final=pin.last_final.isoformat())
        if first > pin.last_final or last < pin.first_final:
            coverage.append({**entry, "status": "FINAL_SOURCE_STALE" if first > pin.last_final else "WINDOW_NOT_OBSERVED"})
            continue
        try:
            rows = parse(pin, league, sources.get("openfootball", pin.url, raw=True), first, last)
            results.extend(rows)
            coverage.append({**entry, "status": "AVAILABLE" if rows else "NO_REPORTED_FINALS", "count": len(rows)})
        except SourceFailure as exc:
            coverage.append({**entry, "status": str(exc)})
        except (TypeError, KeyError, ValueError, AttributeError):
            coverage.append({**entry, "status": "SOURCE_SCHEMA_ERROR"})
    coverage.append(dict(source="openfootball", league="tr.1", status="LICENSE_BLOCKED"))
    return results, coverage
