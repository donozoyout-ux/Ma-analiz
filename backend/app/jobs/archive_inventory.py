"""Read the deployed archive formats through their existing integrity checks."""
from app.api.bundesliga_r2_archive import SEASONS as DE_SEASONS, read_bundesliga_season
from app.api.es_en_r2_archive import EXPECTED, read_season as read_es_en
from app.api.tr_r2_archive import read_turkish_season
from app.jobs.es_en_season_r2 import _name
from app.jobs.openfootball_tr_r2_index import SOURCES


def match_key(row):
    return row["date"], _name(row["home_team"]), _name(row["away_team"])


def has_legacy_archive(league, season):
    return ((league == "de.bl1" and season in DE_SEASONS)
            or (league, season) in EXPECTED or (league == "tr.1" and season in SOURCES))


def read_legacy(store, league, season):
    if league == "de.bl1" and season in DE_SEASONS:
        return read_bundesliga_season(store, season)
    if (league, season) in EXPECTED:
        return read_es_en(store, league, season)
    if league == "tr.1" and season in SOURCES:
        return read_turkish_season(store, season)
    return []


def merge_archives(legacy, daily):
    matches = {}
    for row in (*legacy, *daily):
        key = match_key(row)
        previous = matches.get(key)
        if previous is not None and previous["regulation"] != row["regulation"]:
            raise ValueError("EXISTING_ARCHIVE_SCORE_CONFLICT")
        matches[key] = row
    return list(matches.values())
