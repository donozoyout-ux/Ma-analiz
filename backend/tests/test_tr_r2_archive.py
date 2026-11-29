"""Offline read-only Turkish season index API regression tests."""
import pytest

from app.api.tr_r2_archive import read_turkish_season
from app.jobs.openfootball_tr_r2_index import SOURCES, key_for
from app.storage.archive import archive_partition
from app.storage.r2 import InMemoryObjectStore


@pytest.mark.parametrize("season", ["2024-2025", "2025-2026"])
def test_valid_immutable_r2_index_and_partial_score_labels(season):
    _, total, scores, _, day = SOURCES[season]
    rows = [
        {
            "id": f"fingerprint-{i}", "date": day.isoformat(),
            "home_team": f"Home-{i}", "away_team": f"Away-{i}",
            "round": "—", "league": "tr.1", "season": season, "source": "OpenFootball",
            "status": "SOURCE_REPORTED" if i < scores else "FIXTURE_ONLY",
            "verification": "SOURCE_REPORTED_NOT_INDEPENDENTLY_VERIFIED",
            "regulation": [1, 0] if i < scores else None,
        }
        for i in range(total)
    ]
    store = InMemoryObjectStore()
    receipt = archive_partition(
        store, dataset="source_season_index", season=season, league="tr.1", day=day, rows=rows
    )
    assert receipt.key == key_for(season)
    output = read_turkish_season(store, season)
    assert len(output) == total
    assert sum(r["regulation"] is not None for r in output) == scores
    assert all(r["verification"] == "SOURCE_REPORTED_NOT_INDEPENDENTLY_VERIFIED" for r in output)


def test_tampered_index_is_not_served():
    season = "2024-2025"
    _, total, scored, _, day = SOURCES[season]
    store = InMemoryObjectStore()
    rows = [
        {
            "id": str(i), "date": day.isoformat(),
            "home_team": "Home", "away_team": "Away", "round": "—",
            "league": "tr.1", "season": season, "source": "OpenFootball",
            "status": "SOURCE_REPORTED" if i < scored else "FIXTURE_ONLY",
            "verification": "SOURCE_REPORTED_NOT_INDEPENDENTLY_VERIFIED",
            "regulation": [1, 1] if i < scored else None,
        }
        for i in range(total)
    ]
    receipt = archive_partition(
        store, dataset="source_season_index", season=season, league="tr.1", day=day, rows=rows
    )
    store.put_object(receipt.key, b"altered", content_type="text/plain")
    with pytest.raises(ValueError, match="TR_INDEX_(INTEGRITY_FAILED|NOT_FOUND)"):
        read_turkish_season(store, season)


def test_unreviewed_season_is_rejected():
    with pytest.raises(ValueError, match="UNSUPPORTED_SEASON"):
        read_turkish_season(InMemoryObjectStore(), "2026-2027")
