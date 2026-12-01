"""Explicit aliases for names shared by the Bundesliga bulletin and archive."""
import re
import unicodedata

ALIASES = (
    ("FC Bayern München", "Bayern München", "Bayern Munich"),
    ("Borussia Mönchengladbach", "Bor. Mönchengladbach", "Borussia M'gladbach"),
    ("1. FSV Mainz 05", "FSV Mainz 05", "Mainz 05"),
    ("1. FC Union Berlin", "Union Berlin"),
    ("1. FC Köln", "FC Köln"),
    ("1. FC Heidenheim 1846", "1. FC Heidenheim", "FC Heidenheim"),
    ("SV Werder Bremen", "Werder Bremen"),
    ("TSG 1899 Hoffenheim", "TSG Hoffenheim"),
    ("VfB Stuttgart", "VfB Stuttgart 1893"),
    ("Bayer 04 Leverkusen", "Bayer Leverkusen"),
    ("Hamburger SV", "Hamburg SV"),
    ("FC St. Pauli", "FC St Pauli", "St. Pauli"),
)


def name_key(name):
    value = unicodedata.normalize("NFKD", name.casefold())
    return re.sub(r"[^a-z0-9]+", "", value)


BUNDESLIGA = {name_key(alias): name_key(group[0]) for group in ALIASES for alias in group}


def fixture_team_key(league, name):
    key = name_key(name)
    return BUNDESLIGA.get(key, key) if league == "de.bl1" else key
