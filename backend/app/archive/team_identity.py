"""Explicit, verified cross-source team identity mapping table (no fuzzy matching)."""
from __future__ import annotations

from typing import Any
import unicodedata


def _norm(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


# Verified 1-to-1 mapping: (league_id, normalized_team_name) -> Bzzoiro provider_team_id
VERIFIED_TEAM_IDS: dict[tuple[str, str], int] = {
    # La Liga (es.1) — verified against R2 OpenFootball & Bzzoiro 2025-2026
    ("es.1", "athletic club"): 51,
    ("es.1", "ca osasuna"): 58,
    ("es.1", "osasuna"): 58,
    ("es.1", "club atlético de madrid"): 54,
    ("es.1", "atlético madrid"): 54,
    ("es.1", "deportivo alavés"): 45,
    ("es.1", "elche cf"): 55,
    ("es.1", "elche"): 55,
    ("es.1", "fc barcelona"): 44,
    ("es.1", "barcelona"): 44,
    ("es.1", "getafe cf"): 50,
    ("es.1", "getafe"): 50,
    ("es.1", "girona fc"): 39,
    ("es.1", "levante ud"): 46,
    ("es.1", "rc celta de vigo"): 49,
    ("es.1", "celta vigo"): 49,
    ("es.1", "rcd espanyol de barcelona"): 53,
    ("es.1", "espanyol"): 53,
    ("es.1", "rcd mallorca"): 43,
    ("es.1", "mallorca"): 43,
    ("es.1", "rayo vallecano de madrid"): 40,
    ("es.1", "rayo vallecano"): 40,
    ("es.1", "real betis balompié"): 56,
    ("es.1", "real betis"): 56,
    ("es.1", "real madrid cf"): 57,
    ("es.1", "real madrid"): 57,
    ("es.1", "real oviedo"): 42,
    ("es.1", "real sociedad de fútbol"): 48,
    ("es.1", "real sociedad"): 48,
    ("es.1", "sevilla fc"): 52,
    ("es.1", "sevilla"): 52,
    ("es.1", "valencia cf"): 47,
    ("es.1", "valencia"): 47,
    ("es.1", "villarreal cf"): 41,
    ("es.1", "villarreal"): 41,
}


def resolve_verified_team_id(league: str | None, name: str | None, existing_id: Any = None) -> int | None:
    """Return a verified provider_team_id from an explicit integer ID or verified mapping table."""
    if isinstance(existing_id, int) and not isinstance(existing_id, bool) and existing_id > 0:
        return existing_id
    if not league or not name:
        return None
    return VERIFIED_TEAM_IDS.get((league, _norm(name)))
