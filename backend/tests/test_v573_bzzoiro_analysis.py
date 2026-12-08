"""V5.7.3 tests for Bzzoiro archive adapter, multi-season windows, technical metrics, and European cups."""
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.analysis import advanced_match_analysis as engine
from app.analysis.archive_readback import merge_with_bzzoiro
from app.analysis.european_team_analysis import analyze_european_team
from app.archive.bzzoiro_reader import (
    BZZOIRO_POLICY_VERSION,
    read_local_bzzoiro_archive,
    read_bzzoiro_payload,
)
from app.archive.bzzoiro_transfer import build_transfer_package
from app.jobs.european_league_r2 import LEAGUES, source_block
from app.storage.r2 import InMemoryObjectStore

ISTANBUL = ZoneInfo("Europe/Istanbul")
LOCAL_BZZOIRO_ARCHIVE = Path(__file__).resolve().parents[1] / "data" / "bzzoiro_bulk" / "archive"


def test_real_bzzoiro_archive_counts_and_priority_teams():
    if not LOCAL_BZZOIRO_ARCHIVE.exists():
        pytest.skip("Local bzzoiro_bulk archive not present")

    all_rows = []
    for season in ("2024-2025", "2025-2026", "2026-2027"):
        for league in LEAGUES:
            res = read_local_bzzoiro_archive(LOCAL_BZZOIRO_ARCHIVE, league, season)
            assert res.quarantined == []
            all_rows.extend(res.rows)

    assert len(all_rows) == 5680
    assert sum(1 for r in all_rows if r["regulation"] is not None) == 5680
    assert sum(1 for r in all_rows if r["corners"] is not None) == 3109
    assert sum(1 for r in all_rows if r["yellow_cards"] is not None) == 3960
    assert sum(1 for r in all_rows if r["red_cards"] is not None) == 3960

    cutoff = datetime(2026, 12, 8, 12, 0, tzinfo=ISTANBUL)
    expected_min_20 = {
        "Barcelona": (20, 20),
        "Real Madrid": (20, 20),
        "Manchester City": (20, 20),
        "Liverpool": (20, 20),
        "Bayern München": (20, 20),
        "Hamburger SV": (20, 20),
        "Schalke 04": (11, 11),
    }
    for team, (exp_used_20, exp_tech_20) in expected_min_20.items():
        report = analyze_european_team(all_rows, team, scope="all", cutoff=cutoff, historical=False, last=20)
        assert report["european_history_status"] == "NOT_AVAILABLE"
        assert report["european_matches"] == 0
        assert report["windows"]["20"]["matches"] == exp_used_20
        assert report["technical_windows"]["20"]["corners_for"]["sample_size"] == exp_tech_20
        if team == "Schalke 04":
            assert report["windows"]["20"]["status"] == "INSUFFICIENT_DATA"
            assert report["windows"]["20"]["required_matches"] == 20
        else:
            assert report["windows"]["20"]["status"] == "AVAILABLE"


def test_real_zero_vs_missing_none_and_quarantine():
    rows = [
        {
            "id": "m1", "date": "2026-10-01", "home_team": "Team A", "away_team": "Team B",
            "regulation": (1, 0), "observed_at": datetime(2026, 10, 2, tzinfo=ISTANBUL),
            "corners": (5, 3), "first_half_corners": None,
            "yellow_cards": (2, 1), "red_cards": (0, 0), "referee": "Ref 1",
        },
        {
            "id": "m2", "date": "2026-10-08", "home_team": "Team A", "away_team": "Team C",
            "regulation": (2, 2), "observed_at": datetime(2026, 10, 9, tzinfo=ISTANBUL),
            "corners": None, "first_half_corners": None,
            "yellow_cards": None, "red_cards": None, "referee": None,
        },
    ]
    tech = engine.technical_from_rows(rows, "Team A")
    assert tech["corners_for"] == {"status": "AVAILABLE", "sample_size": 1, "missing": 1, "total": 5, "average": 5.0}
    assert tech["red_cards"] == {"status": "AVAILABLE", "sample_size": 1, "missing": 1, "total": 0, "average": 0.0}
    assert tech["first_half_corners_for"] == {"status": "NOT_AVAILABLE", "sample_size": 0, "missing": 2, "total": None, "average": None}

    # Cross-source score conflict is quarantined
    base = [{"id": "of1", "date": "2026-10-01", "home_team": "Barcelona", "away_team": "Getafe",
             "regulation": (2, 0), "observed_at": datetime(2026, 10, 2, tzinfo=ISTANBUL)}]
    bzz = [{"id": "bzz1", "date": "2026-10-01", "home_team": "FC Barcelona", "away_team": "Getafe CF",
            "regulation": (1, 0), "observed_at": datetime(2026, 10, 2, tzinfo=ISTANBUL)}]
    merged, quarantined = merge_with_bzzoiro(base, bzz)
    assert merged == []
    assert len(quarantined) == 1 and quarantined[0]["reason"] == "CROSS_SOURCE_SCORE_CONFLICT"


def test_european_scopes_do_not_mislabel_domestic_matches():
    rows = [
        {"id": "d1", "date": "2026-09-01", "league": "de.bl1", "home_team": "FC Bayern München", "away_team": "HSV",
         "regulation": (3, 1), "observed_at": datetime(2026, 9, 2, tzinfo=ISTANBUL), "competition_scope": "domestic"},
        {"id": "u1", "date": "2026-09-15", "league": "uefa.cl", "home_team": "FC Bayern München", "away_team": "Arsenal",
         "regulation": (2, 1), "observed_at": datetime(2026, 9, 16, tzinfo=ISTANBUL), "competition_scope": "european"},
    ]
    cutoff = datetime(2026, 10, 1, tzinfo=ISTANBUL)
    eu_only = analyze_european_team(rows, "Bayern München", scope="european", cutoff=cutoff)
    assert eu_only["european_matches"] == 1
    assert eu_only["domestic_matches"] == 1
    assert eu_only["leagues_used"] == ["uefa.cl"]
    assert eu_only["coverage"]["eligible"] == 1

    all_comp = analyze_european_team(rows, "Bayern München", scope="all", cutoff=cutoff)
    assert all_comp["coverage"]["eligible"] == 2
    assert all_comp["leagues_used"] == ["de.bl1", "uefa.cl"]


def test_transfer_package_and_super_lig_license_guard():
    assert source_block("tr.1", "2026-2027") == "BLOCKED_SOURCE_LICENSE"
    if not LOCAL_BZZOIRO_ARCHIVE.exists():
        pytest.skip("Local bzzoiro_bulk archive not present")

    store = InMemoryObjectStore()
    pkg = build_transfer_package(LOCAL_BZZOIRO_ARCHIVE, store=store)
    assert pkg["r2_write_performed"] is False
    assert pkg["policy"] == BZZOIRO_POLICY_VERSION
    assert pkg["super_lig_license_block_preserved"] is True
    assert pkg["totals"]["partitions"] == 21
    assert pkg["totals"]["eligible_partitions"] == 20
    assert pkg["totals"]["rows"] == 5680
    assert pkg["totals"]["eligible_rows"] == 5558
    assert pkg["totals"]["r2_collisions"] == 0


def test_v3_daily_match_receives_bzzoiro_technical_windows(monkeypatch):
    from datetime import timezone
    import hashlib
    import json
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from app.api import daily_prediction as v3_api
    from app.api import r2_match_analysis as r2_api
    from app.archive.bzzoiro_reader import bzzoiro_manifest_r2_key, bzzoiro_r2_key
    from app.main import app
    from app.storage.r2 import parquet_bytes
    from test_bundesliga_r2_archive import setup_archive

    store, _ = setup_archive(monkeypatch)
    store.client = SimpleNamespace(close=lambda: None)
    monkeypatch.setattr(r2_api, "R2ObjectStore", lambda **_: store)
    monkeypatch.setattr(v3_api, "ready_analysis", lambda *a, **k: None)

    base_rows = r2_api.load("de.bl1", "2024-2025")
    scored_rows = [r for r in base_rows if r["regulation"] is not None]
    sample = scored_rows[-1]
    synthetic_bzz = [
        {
            "provider": "bzzoiro",
            "provider_match_id": f"syn-{i}",
            "league_id": "7",
            "season": "676",
            "home_team": r["home_team"],
            "away_team": r["away_team"],
            "kickoff_utc": datetime.fromisoformat(f"{r['date']}T15:00:00+00:00"),
            "status": "FINISHED",
            "home_score": r["regulation"][0],
            "away_score": r["regulation"][1],
            "home_corners": 5,
            "away_corners": 3,
            "home_yellow_cards": 2,
            "away_yellow_cards": 1,
            "home_red_cards": 0,
            "away_red_cards": 0,
            "first_half_home_corners": 2,
            "first_half_away_corners": 1,
            "referee": "Test Ref",
            "referee_id": 1,
            "home_provider_team_id": 100 + i,
            "away_provider_team_id": 200 + i,
            "observed_at": datetime(2024, 8, 1, tzinfo=timezone.utc),
            "source_url": "https://sports.bzzoiro.com/api/v2/events/1/",
            "source_licence": "bzzoiro",
        }
        for i, r in enumerate(scored_rows[:-1])
    ]
    payload = parquet_bytes(synthetic_bzz)
    store.put_object(bzzoiro_r2_key("de.bl1", "2024-2025"), payload, content_type="application/octet-stream")
    manifest = {
        "provider": "bzzoiro", "league": "de.bl1", "season": "2024-2025",
        "policy": BZZOIRO_POLICY_VERSION, "key": bzzoiro_r2_key("de.bl1", "2024-2025"),
        "sha256": hashlib.sha256(payload).hexdigest(), "row_count": len(synthetic_bzz),
    }
    store.put_object(bzzoiro_manifest_r2_key("de.bl1", "2024-2025"), json.dumps(manifest).encode(), content_type="application/json")

    client = TestClient(app)
    resp = client.get("/api/v1/analysis/v3/daily-match", params={
        "league": "de.bl1", "season": "2024-2025", "day": sample["date"],
        "home_team": sample["home_team"], "away_team": sample["away_team"],
    })
    assert resp.status_code == 200
    body = resp.json()
    assert "technical_windows" in body["teams"][0]
    assert "technical_venue" in body["teams"][0]
