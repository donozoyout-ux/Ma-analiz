"""V10.8 archive scope: approved tr.1 exception + expansion league mappings.

The account holder approved the Bzzoiro licence (v4.0) for tr.1 2026-2027 and
the eight-league archive expansion (issue #201 decision thread, 2026-12-20).
These tests pin the exception, the mappings and the unchanged bulletin gates.
"""
import json
from pathlib import Path

import pytest

from app.archive.bzzoiro_reader import (BZZOIRO_ARCHIVE_LEAGUE_IDS, BZZOIRO_ARCHIVE_SEASON_IDS,
                                        BZZOIRO_LEAGUE_IDS, BZZOIRO_SEASON_IDS)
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
    assert BZZOIRO_ARCHIVE_LEAGUE_IDS == {**BZZOIRO_LEAGUE_IDS,
                                           **{k: v[0] for k, v in EXPANSION.items()}}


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
