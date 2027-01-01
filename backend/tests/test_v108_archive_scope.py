"""V10.8 archive scope: approved tr.1 exception + expansion league mappings.

The account holder approved the Bzzoiro licence (v4.0) for tr.1 2026-2027 and
the eight-league archive expansion (issue #201 decision thread, 2026-12-20).
These tests pin the exception, the mappings and the unchanged bulletin gates.
"""
import json
from pathlib import Path

import pytest

from app.archive.bzzoiro_reader import (BZZOIRO_ARCHIVE_LEAGUE_IDS, BZZOIRO_ARCHIVE_SEASON_IDS,
                                        BZZOIRO_LEAGUE_IDS, BZZOIRO_SEASON_IDS,
                                        BZZOIRO_V110_LEAGUE_IDS, BZZOIRO_V110_SEASON_IDS)
from app.archive.versioned_archive import scope
from app.jobs.european_league_r2 import (BZZOIRO_LICENSE_EXCEPTIONS, bzzoiro_archive_allowed,
                                         source_block)

EXPANSION = {
    "en.2": ("12", "1111"), "en.3": ("86", "1655"), "en.4": ("87", "1674"),
    "de.2": ("94", "1967"), "nl.1": ("10", "1268"), "pt.1": ("2", "1310"),
    "sco.1": ("13", "1355"), "gr.1": ("24", "1569"),
}


def test_source_block_gates_unchanged():
    # OpenFootball/bulletin gates keep reporting TR blocked; nothing else moved.
    assert source_block("tr.1", "2026-2027") == "BLOCKED_SOURCE_LICENSE"
    assert source_block("tr.1", "2027-2028") == "BLOCKED_SOURCE_LICENSE"
    assert source_block("en.pl", "2026-2027") is None


def test_archive_helper_and_exception():
    assert BZZOIRO_LICENSE_EXCEPTIONS == frozenset({("tr.1", "2026-2027")})
    assert bzzoiro_archive_allowed("tr.1", "2026-2027") is True
    assert bzzoiro_archive_allowed("tr.1", "2027-2028") is False
    assert bzzoiro_archive_allowed("en.pl", "2026-2027") is True
    # Expansion leagues are outside the OpenFootball bulletin scope; the
    # archive gate allows them (membership is enforced by scope()).
    assert bzzoiro_archive_allowed("en.2", "2026-2027") is True


def test_scope_tr1_approved_and_future_stays_closed():
    assert scope("tr.1", "2026-2027") == ("11", "1539")
    with pytest.raises(ValueError):
        scope("tr.1", "2027-2028")   # unmapped season
    with pytest.raises(ValueError):
        scope("tr.1", "2023-2024")   # unmapped season
    with pytest.raises(ValueError):
        scope("xx.1", "2026-2027")   # unmapped league


def test_expansion_mappings_and_scope():
    for league, (lid, sid) in EXPANSION.items():
        assert BZZOIRO_ARCHIVE_LEAGUE_IDS[league] == lid
        assert BZZOIRO_ARCHIVE_SEASON_IDS[(league, "2026-2027")] == sid
        assert scope(league, "2026-2027") == (lid, sid)


def test_bulletin_maps_untouched():
    # Daily bulletin/calendar/raw pipelines keep the original 7-league maps.
    assert set(BZZOIRO_LEAGUE_IDS) == {"be.1", "de.bl1", "en.pl", "es.1", "fr.1", "it.1", "tr.1"}
    assert ("en.2", "2026-2027") not in BZZOIRO_SEASON_IDS
    assert ("at.1", "2026-2027") not in BZZOIRO_SEASON_IDS
    assert BZZOIRO_ARCHIVE_LEAGUE_IDS == {**BZZOIRO_LEAGUE_IDS,
                                           **{k: v[0] for k, v in EXPANSION.items()},
                                           **BZZOIRO_V110_LEAGUE_IDS}


def test_v110_european_expansion_resolves():
    # Account-holder request 2027-01-01: every European first division the
    # Bzzoiro catalog covers, plus the second tiers of the biggest nations.
    from app.api.cup_fixture_display import NAMES, SEASON
    assert len(BZZOIRO_V110_LEAGUE_IDS) == 18
    for league, lid in BZZOIRO_V110_LEAGUE_IDS.items():
        assert league in NAMES, league
        sid = BZZOIRO_V110_SEASON_IDS[(league, SEASON)]
        assert scope(league, SEASON) == (lid, sid), league
        assert bzzoiro_archive_allowed(league, SEASON) is True, league
    # Registered identities must equal the licensed discovery evidence.
    path = Path(__file__).resolve().parents[2] / "reports" / "V110_top_league_discovery.json"
    if path.exists():
        doc = json.loads(path.read_text(encoding="utf-8"))["leagues"]
        checked = 0
        for league, lid in BZZOIRO_V110_LEAGUE_IDS.items():
            entry = doc.get(league)
            if not entry:
                continue
            assert entry["league_id"] == lid, league
            assert entry["seasons"]["2026"] == BZZOIRO_V110_SEASON_IDS[(league, SEASON)], league
            checked += 1
        assert checked == len(BZZOIRO_V110_LEAGUE_IDS)


def test_discovery_evidence_matches_mappings():
    path = Path(__file__).resolve().parents[2] / "reports" / "V10.8_season_discovery.json"
    if not path.exists():
        pytest.skip("discovery evidence file not present")
    doc = json.loads(path.read_text(encoding="utf-8"))
    checked = 0
    for key, entry in doc.items():
        if key == "leagues_listed" or key.startswith("verify:"):
            continue
        if entry.get("season_id_2026_2027"):
            assert BZZOIRO_ARCHIVE_LEAGUE_IDS[key] == entry["league_id"], key
            assert BZZOIRO_ARCHIVE_SEASON_IDS[(key, "2026-2027")] == entry["season_id_2026_2027"], key
            checked += 1
    for key, entry in doc.items():
        if key.startswith("verify:"):
            assert entry["match"] is True, key
    # 14 name-matched leagues (tr.1 is verified through the verify:* entries).
    assert checked >= 14


def test_home_calendar_cross_verification():
    # The display layer already used en.2/nl.1 IDs; they must agree exactly.
    from app.api.home_calendar import EXTRA
    for league in ("en.2", "nl.1"):
        assert EXTRA[league] == (BZZOIRO_ARCHIVE_LEAGUE_IDS[league],
                                 BZZOIRO_ARCHIVE_SEASON_IDS[(league, "2026-2027")])


def test_feed_scope_leagues_agree_with_archive():
    # V10.8 feed-scope expansion: every display-scope league outside the daily
    # bulletin must resolve through the same licensed archive identities.
    from app.api.cup_fixture_display import NAMES, SEASON
    from app.archive.versioned_archive import scope
    from app.api.r2_daily_bulletin import DOMESTIC_LEAGUES
    expanded = {"pt.1", "en.3", "en.4", "de.2", "sco.1", "gr.1"}
    assert expanded <= set(NAMES)
    assert not (expanded & set(DOMESTIC_LEAGUES))  # display feed only, bulletin untouched
    for league in sorted(expanded):
        assert scope(league, SEASON) == (BZZOIRO_ARCHIVE_LEAGUE_IDS[league],
                                         BZZOIRO_ARCHIVE_SEASON_IDS[(league, "2026-2027")])


def test_v110_historical_seasons_resolve():
    # Account-holder request 2027-01-01 (step 2 of 2): the archive backfill
    # registry for the 18 V110 leagues, 2021-22 .. 2025-26.
    from app.archive.bzzoiro_reader import (BZZOIRO_ARCHIVE_SEASON_IDS,
                                            BZZOIRO_V110_HISTORICAL_SEASONS)
    assert len(BZZOIRO_V110_HISTORICAL_SEASONS) == 90
    assert scope("fr.2", "2025-2026") == ("89", "1849")
    assert scope("at.1", "2021-2022") == ("96", "2004")
    assert scope("se.1", "2023-2024") == ("26", "12")
    for (league, season), sid in BZZOIRO_V110_HISTORICAL_SEASONS.items():
        assert bzzoiro_archive_allowed(league, season) is True
        assert BZZOIRO_ARCHIVE_SEASON_IDS[(league, season)] == sid
    # The licensed discovery evidence must equal the registry.
    path = Path(__file__).resolve().parents[2] / "reports" / "V110_historical_seasons.json"
    if path.exists():
        doc = json.loads(path.read_text(encoding="utf-8"))
        checked = 0
        for league, entry in doc.items():
            for year, sid in entry.get("years", {}).items():
                key = (league, f"{year}-{int(year) + 1}")
                if key in BZZOIRO_V110_HISTORICAL_SEASONS:
                    assert BZZOIRO_V110_HISTORICAL_SEASONS[key] == sid, key
                    checked += 1
        assert checked == 90


def test_v110_collector_maps_agree_with_registry():
    # The backfill collector hardcodes its maps; they must not drift from the
    # archive registry (league ids and per-league season ids for V110).
    from scripts import v109_collect_history as collector
    from app.archive.bzzoiro_reader import (BZZOIRO_ARCHIVE_LEAGUE_IDS,
                                            BZZOIRO_V110_HISTORICAL_SEASONS,
                                            BZZOIRO_V110_SEASON_IDS)
    assert collector.LEAGUE_IDS == BZZOIRO_ARCHIVE_LEAGUE_IDS
    v110 = {**BZZOIRO_V110_SEASON_IDS, **BZZOIRO_V110_HISTORICAL_SEASONS}
    for (league, season), sid in v110.items():
        assert collector.SEASON_IDS[league][int(season[:4])] == sid, (league, season)


def test_v110_skip_existing_default_tracks_latest_pin():
    # --skip-existing must default to the newest cumulative base pin, never a
    # frozen historical one, or published matches get silently re-collected
    # (wasted quota; the append step rejects the duplicates).
    from scripts import v109_collect_history as collector
    from app.api.v751_history_coverage import BASE_COUNTS
    pin = collector.skip_existing_default_pin()
    assert pin == max(BASE_COUNTS, key=BASE_COUNTS.get)
    assert BASE_COUNTS[pin] == max(BASE_COUNTS.values())


def test_v109_historical_seasons_resolve():
    # V10.9 (account-holder request 2026-12-26/27): historical seasons for the
    # card/corner backfill resolve through scope() and pass the licence gate.
    assert scope("en.2", "2024-2025") == ("12", "242")
    assert scope("nl.1", "2021-2022") == ("10", "275")
    assert scope("en.pl", "2023-2024") == ("1", "335")
    assert scope("de.bl1", "2022-2023") == ("5", "225")
    assert scope("gr.1", "2025-2026") == ("24", "364")
    for pair in (("en.2", "2024-2025"), ("nl.1", "2021-2022"),
                 ("en.pl", "2023-2024"), ("gr.1", "2025-2026")):
        assert bzzoiro_archive_allowed(*pair) is True


def test_v109_tr1_history_stays_closed():
    # tr.1 is licence-sensitive; its pre-2024 seasons stay deliberately unmapped
    # (test_scope_tr1_approved_and_future_stays_closed pins them closed).
    from app.archive.bzzoiro_reader import BZZOIRO_HISTORICAL_ARCHIVE_SEASONS
    for year in ("2021-2022", "2022-2023", "2023-2024"):
        assert ("tr.1", year) not in BZZOIRO_HISTORICAL_ARCHIVE_SEASONS
    with pytest.raises(ValueError):
        scope("tr.1", "2023-2024")


def test_v109_historical_matches_discovery_evidence():
    # Every registered historical id must equal the licensed discovery value.
    path = Path(__file__).resolve().parents[2] / "reports" / "V10.9_season_discovery.json"
    if not path.exists():
        pytest.skip("V10.9 discovery evidence not present")
    from app.archive.bzzoiro_reader import BZZOIRO_HISTORICAL_ARCHIVE_SEASONS
    season_map = json.loads(path.read_text(encoding="utf-8"))["season_map"]
    checked = 0
    for league, years in season_map.items():
        if league == "tr.1":
            continue  # deliberately excluded from the historical registry
        for year, sid in years.items():
            key = (league, f"{year}-{int(year) + 1}")
            if key in BZZOIRO_HISTORICAL_ARCHIVE_SEASONS:
                assert BZZOIRO_HISTORICAL_ARCHIVE_SEASONS[key] == sid, key
                checked += 1
    # 6 core leagues (ex-tr.1) x 3 seasons + 8 expansion leagues x 5 seasons = 58.
    assert checked >= 55
