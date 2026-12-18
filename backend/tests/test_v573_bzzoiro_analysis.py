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

    # Cross-source score conflict is quarantined (matched via verified provider_team_id or exact identity)
    base = [{"id": "of1", "date": "2026-10-01", "home_team": "FC Barcelona", "away_team": "Getafe CF",
             "home_provider_team_id": 44, "away_provider_team_id": 58,
             "regulation": (2, 0), "observed_at": datetime(2026, 10, 2, tzinfo=ISTANBUL)}]
    bzz = [{"id": "bzz1", "date": "2026-10-01", "home_team": "FC Barcelona", "away_team": "Getafe CF",
            "home_provider_team_id": 44, "away_provider_team_id": 58,
            "regulation": (1, 0), "observed_at": datetime(2026, 10, 2, tzinfo=ISTANBUL)}]
    merged, quarantined = merge_with_bzzoiro(base, bzz)
    assert merged == []
    assert len(quarantined) == 1 and quarantined[0]["reason"] == "CROSS_SOURCE_SCORE_CONFLICT"


def test_european_scopes_do_not_mislabel_domestic_matches():
    rows = [
        {"id": "d1", "date": "2026-09-01", "league": "de.bl1", "home_team": "FC Bayern München", "away_team": "HSV",
         "home_provider_team_id": 79, "away_provider_team_id": 96,
         "regulation": (3, 1), "observed_at": datetime(2026, 9, 2, tzinfo=ISTANBUL), "competition_scope": "domestic"},
        {"id": "u1", "date": "2026-09-15", "league": "uefa.cl", "home_team": "FC Bayern München", "away_team": "Arsenal",
         "home_provider_team_id": 79, "away_provider_team_id": 15,
         "regulation": (2, 1), "observed_at": datetime(2026, 9, 16, tzinfo=ISTANBUL), "competition_scope": "european"},
    ]
    cutoff = datetime(2026, 10, 1, tzinfo=ISTANBUL)
    eu_only = analyze_european_team(rows, "Bayern München", scope="european", cutoff=cutoff, team_id=79)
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
            "league_id": "5",
            "season": "227",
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
        for i, r in enumerate(scored_rows)
    ]
    payload = parquet_bytes(synthetic_bzz)
    store.put_object(bzzoiro_r2_key("de.bl1", "2024-2025"), payload, content_type="application/octet-stream")
    manifest = {
        "provider": "bzzoiro", "league": "de.bl1", "season": "2024-2025",
        "policy": BZZOIRO_POLICY_VERSION, "key": bzzoiro_r2_key("de.bl1", "2024-2025"),
        "sha256": hashlib.sha256(payload).hexdigest(), "size_bytes": len(payload), "row_count": len(synthetic_bzz),
    }
    store.put_object(bzzoiro_manifest_r2_key("de.bl1", "2024-2025"), json.dumps(manifest).encode(), content_type="application/json")
    r2_api.read_snapshot(store, "de.bl1", "2024-2025")

    client = TestClient(app)
    resp = client.get("/api/v1/analysis/v3/daily-match", params={
        "league": "de.bl1", "season": "2024-2025", "day": sample["date"],
        "home_team": sample["home_team"], "away_team": sample["away_team"],
    })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "technical_windows" in body["teams"][0]
    assert "technical_venue" in body["teams"][0]


def _make_raw_bzz_row(**overrides):
    from datetime import timezone
    base = {
        "provider": "bzzoiro",
        "provider_match_id": "9001",
        "league_id": "5",
        "season": "227",
        "home_team": "FC Bayern München",
        "away_team": "Hamburger SV",
        "kickoff_utc": datetime(2024, 9, 1, 15, 0, tzinfo=timezone.utc),
        "status": "FINISHED",
        "home_score": 2,
        "away_score": 0,
        "home_corners": 6,
        "away_corners": 2,
        "home_yellow_cards": 1,
        "away_yellow_cards": 3,
        "home_red_cards": 0,
        "away_red_cards": 0,
        "first_half_home_corners": 3,
        "first_half_away_corners": 1,
        "referee": "Ref A",
        "referee_id": 10,
        "home_provider_team_id": 79,
        "away_provider_team_id": 96,
        "observed_at": datetime(2024, 9, 2, 10, 0, tzinfo=timezone.utc),
        "statistics_cache_observed_at": datetime(2024, 9, 2, 10, 0, tzinfo=timezone.utc),
        "source_url": "https://sports.bzzoiro.com/api/v2/events/9001/",
        "source_licence": "bzzoiro",
    }
    base.update(overrides)
    return base


def test_v576_scope_team_id_triple_conflict_and_manifest_sha_validation():
    import json
    from app.archive.bzzoiro_reader import (
        bzzoiro_manifest_r2_key,
        bzzoiro_r2_key,
        normalize_bzzoiro_row,
        read_r2_bzzoiro_archive,
    )
    from app.storage.r2 import parquet_bytes

    # 1. Wrong league_id / season rejected
    assert normalize_bzzoiro_row(_make_raw_bzz_row(league_id="999"), league="de.bl1", season="2024-2025") is None
    assert normalize_bzzoiro_row(_make_raw_bzz_row(season="999"), league="de.bl1", season="2024-2025") is None
    # 2. Missing / identical team IDs rejected
    assert normalize_bzzoiro_row(_make_raw_bzz_row(home_provider_team_id=None), league="de.bl1", season="2024-2025") is None
    assert normalize_bzzoiro_row(_make_raw_bzz_row(home_provider_team_id=79, away_provider_team_id=79), league="de.bl1", season="2024-2025") is None
    # 3. Triple conflicting match stays permanently quarantined
    triple = [
        _make_raw_bzz_row(provider_match_id="m1", home_score=2, away_score=0),
        _make_raw_bzz_row(provider_match_id="m2", home_score=1, away_score=1),
        _make_raw_bzz_row(provider_match_id="m3", home_score=2, away_score=0),
    ]
    res = read_bzzoiro_payload(parquet_bytes(triple), league="de.bl1", season="2024-2025")
    assert res.rows == []
    assert len(res.quarantined) == 2

    # 4. Missing manifest SHA-256 rejected & Super Lig license block enforced
    store = InMemoryObjectStore()
    payload = parquet_bytes([_make_raw_bzz_row()])
    store.put_object(bzzoiro_r2_key("de.bl1", "2024-2025"), payload, content_type="application/octet-stream")
    bad_manifest = {"provider": "bzzoiro", "league": "de.bl1", "season": "2024-2025",
                    "policy": BZZOIRO_POLICY_VERSION, "key": bzzoiro_r2_key("de.bl1", "2024-2025"),
                    "size_bytes": len(payload), "row_count": 1}
    store.put_object(bzzoiro_manifest_r2_key("de.bl1", "2024-2025"), json.dumps(bad_manifest).encode(), content_type="application/json")
    with pytest.raises(ValueError, match="BZZOIRO_MANIFEST_SHA256_REQUIRED"):
        read_r2_bzzoiro_archive(store, "de.bl1", "2024-2025")
    with pytest.raises(ValueError, match="BLOCKED_SOURCE_LICENSE"):
        read_r2_bzzoiro_archive(store, "tr.1", "2026-2027")


def test_v576_same_name_different_team_id_and_technical_time_leakage():
    # Same team name but conflicting provider_team_id must NOT merge
    base = [{"id": "base-1", "date": "2024-09-01", "home_team": "FC Bayern", "away_team": "HSV",
             "home_provider_team_id": 79, "away_provider_team_id": 96,
             "regulation": (2, 0), "observed_at": datetime(2024, 9, 2, tzinfo=ISTANBUL)}]
    bzz = [{"id": "bzz-1", "date": "2024-09-01", "home_team": "FC Bayern", "away_team": "HSV",
            "home_provider_team_id": 999, "away_provider_team_id": 96,
            "regulation": (2, 0), "corners": (7, 2), "observed_at": datetime(2024, 9, 2, tzinfo=ISTANBUL)}]
    merged, _ = merge_with_bzzoiro(base, bzz)
    assert len(merged) == 2

    # Technical data observed AFTER cutoff must NOT leak into historical analysis even if score observed_at < cutoff
    cutoff = datetime(2024, 9, 5, tzinfo=ISTANBUL)
    row_leak = {
        "id": "m-leak", "date": "2024-09-01", "home_team": "Team A", "away_team": "Team B",
        "regulation": (1, 0),
        "observed_at": datetime(2024, 9, 2, tzinfo=ISTANBUL),
        "technical_observed_at": datetime(2024, 9, 10, tzinfo=ISTANBUL),
        "corners": (8, 3), "yellow_cards": (2, 1), "red_cards": (0, 0),
    }
    tech_hist = engine.technical_from_rows([row_leak], "Team A", cutoff=cutoff, historical=True)
    assert tech_hist["corners_for"]["status"] == "NOT_AVAILABLE"
    assert tech_hist["corners_for"]["sample_size"] == 0


def test_v576_european_team_analysis_indexed_cache_and_daily_preview_multiseason(monkeypatch):
    from datetime import date
    from fastapi.testclient import TestClient
    from app.analysis import daily_preview
    from app.api import european_cups as eu_api
    from app.main import app

    eu_api._EURO_SEASON_CACHE.clear()
    eu_api._TEAM_LEAGUE_INDEX.clear()
    eu_api._TEAM_ID_LEAGUE_INDEX.clear()

    calls = []
    def fake_load(league, season):
        calls.append((league, season))
        if league == "de.bl1":
            return [
                {"id": f"{season}-{i}", "date": f"{season[:4]}-09-{i+1:02}", "league": "de.bl1", "season": season,
                 "home_team": "FC Bayern München", "away_team": f"Opp {i}",
                 "home_provider_team_id": 79, "away_provider_team_id": 200 + i,
                 "regulation": (2, 0), "observed_at": datetime(2024, 10, 1, tzinfo=ISTANBUL),
                 "corners": (6, 2), "yellow_cards": (1, 2), "red_cards": (0, 0)}
                for i in range(10)
            ]
        return []

    monkeypatch.setattr(eu_api, "load_r2_season", fake_load)
    client = TestClient(app)

    # Cold call locates de.bl1 and stops after 2 seasons (>= 20 matches) instead of scanning all 21
    cold = client.get("/api/v1/competitions/europe/team-analysis", params={"team": "FC Bayern München", "last": 20})
    assert cold.status_code == 200
    assert cold.json()["windows"]["20"]["matches"] == 20
    assert cold.json()["european_history_status"] == "NOT_AVAILABLE"
    cold_calls = len(calls)
    assert cold_calls < 21

    # Warm call hits cache + team-league index with 0 extra R2 season loads
    warm = client.get("/api/v1/competitions/europe/team-analysis", params={"team": "FC Bayern München", "last": 20})
    assert warm.status_code == 200
    assert len(calls) == cold_calls

    # Multi-season daily_preview early-stop & partial degradation
    seen_seasons = []
    def fake_legacy(reads, league, season):
        seen_seasons.append(season)
        if season == "2024-2025":
            raise RuntimeError("OLDER_SEASON_UNAVAILABLE")
        return [
            {"id": f"{season}-{i}", "date": f"{season[:4]}-09-{i+1:02}", "league": league, "season": season,
             "home_team": "A", "away_team": "B", "regulation": (1, 0),
             "observed_at": datetime(2025, 1, 1, tzinfo=ISTANBUL)}
            for i in range(12)
        ]

    monkeypatch.setattr(daily_preview, "read_legacy_history", fake_legacy)
    hist, _ = daily_preview.history_for_fixture_day(
        InMemoryObjectStore(), "de.bl1", "2026-2027", date(2026, 12, 1), target_teams=("A", "B")
    )
    assert len(hist) == 24
    assert seen_seasons == ["2026-2027", "2025-2026"]


def test_v577_unscored_observed_at_ambiguous_identity_and_partial_cache_guard(monkeypatch):
    from datetime import date
    from app.analysis import daily_preview
    from app.analysis.european_team_analysis import resolve_team_rows

    # 1. Unscored fixture + Bzzoiro score must use score's observed_at, never old fixture observed_at
    old_fixture_obs = datetime(2024, 8, 1, tzinfo=ISTANBUL)
    new_score_obs = datetime(2024, 9, 2, 12, 0, tzinfo=ISTANBUL)
    base = [{"id": "fix-1", "date": "2024-09-01", "home_team": "FC Bayern München", "away_team": "HSV",
             "home_provider_team_id": 79, "away_provider_team_id": 96,
             "regulation": None, "observed_at": old_fixture_obs}]
    bzz = [{"id": "bzz-1", "date": "2024-09-01", "home_team": "FC Bayern München", "away_team": "HSV",
            "home_provider_team_id": 79, "away_provider_team_id": 96,
            "regulation": (3, 0), "observed_at": new_score_obs}]
    merged, _ = merge_with_bzzoiro(base, bzz)
    assert len(merged) == 1
    assert merged[0]["regulation"] == (3, 0)
    assert merged[0]["observed_at"] == new_score_obs

    # 2. Ambiguous / fuzzy-only team identity must not merge across different provider IDs
    ambiguous_rows = [
        {"id": "a1", "date": "2024-09-01", "league": "es.1", "home_team": "FC Barcelona", "away_team": "X",
         "home_provider_team_id": 44, "away_provider_team_id": 10, "regulation": (2, 0), "observed_at": old_fixture_obs},
        {"id": "a2", "date": "2024-09-02", "league": "ec.1", "home_team": "Barcelona SC", "away_team": "Y",
         "home_provider_team_id": 9999, "away_provider_team_id": 11, "regulation": (1, 1), "observed_at": old_fixture_obs},
    ]
    scoped, meta = resolve_team_rows(ambiguous_rows, "Barcelona")
    assert scoped == []
    assert meta["ambiguous_identity"] is True

    # 3. Non-404 Bzzoiro error in daily_preview marks partial=True and is NOT cached in _HISTORY
    daily_preview._HISTORY.clear()
    calls = []
    monkeypatch.setattr(daily_preview, "read_legacy_history", lambda *a, **k: (calls.append(1) or [
        {"id": "l1", "date": "2026-11-01", "league": "de.bl1", "season": "2026-2027",
         "home_team": "A", "away_team": "B", "regulation": (1, 0), "observed_at": old_fixture_obs}
    ]))
    monkeypatch.setattr(daily_preview, "read_r2_bzzoiro_archive", lambda *a, **k: (_ for _ in ()).throw(ValueError("BZZOIRO_SHA256_MISMATCH")))
    rows, _, cov = daily_preview.history_for_fixture_day(
        InMemoryObjectStore(), "de.bl1", "2026-2027", date(2026, 12, 1), return_coverage=True
    )
    assert len(rows) == 1
    assert cov["partial"] is True
    assert cov["issues"][0]["error"] == "ValueError"

    first_cached = daily_preview.cached_history_for_day(
        InMemoryObjectStore(), "de.bl1", "2026-2027", date(2026, 12, 1), target_teams=("A", "B")
    )
    second_cached = daily_preview.cached_history_for_day(
        InMemoryObjectStore(), "de.bl1", "2026-2027", date(2026, 12, 1), target_teams=("A", "B")
    )
    assert len(first_cached) == 1 and len(second_cached) == 1
    assert len(calls) >= 4  # Partial history was never cached across calls


def test_v579_verified_team_identity_dedup_date_mismatch_and_separate_sources():
    from app.analysis.r2_match_analysis import deduplicate

    old_obs = datetime(2025, 8, 17, tzinfo=ISTANBUL)
    # 1. OpenFootball "Real Madrid CF" + "RCD Mallorca" merges with Bzzoiro "Real Madrid" (57) + "Mallorca" (43)
    of_row = {
        "id": "of-1", "league": "es.1", "season": "2025-2026", "date": "2025-08-30",
        "home_team": "Real Madrid CF", "away_team": "RCD Mallorca",
        "regulation": (2, 1), "observed_at": old_obs, "source_url": "https://openfootball.example/es.json",
    }
    bzz_row = {
        "id": "bzz-1", "league": "es.1", "season": "2025-2026", "date": "2025-08-30",
        "home_team": "Real Madrid", "away_team": "Mallorca",
        "home_provider_team_id": 57, "away_provider_team_id": 43,
        "regulation": (2, 1), "corners": (7, 2), "yellow_cards": (1, 3), "red_cards": (0, 0),
        "observed_at": datetime(2026, 12, 6, tzinfo=ISTANBUL),
        "technical_observed_at": datetime(2026, 12, 6, tzinfo=ISTANBUL),
        "source_url": "https://sports.bzzoiro.com/api/v2/events/1/",
        "source_licence": "bzzoiro",
    }
    merged, quarantined = merge_with_bzzoiro([of_row], [bzz_row])
    assert quarantined == []
    assert len(merged) == 1
    assert merged[0]["corners"] == (7, 2)
    assert merged[0]["score_source"] == "https://openfootball.example/es.json"
    assert merged[0]["technical_source"] == "https://sports.bzzoiro.com/api/v2/events/1/"
    assert len(deduplicate(merged)) == 1

    # 2. Same teams & season on DIFFERENT dates -> quarantined as DATE_MISMATCH_REVIEW (no auto-merge/dup)
    bzz_diff_date = {**bzz_row, "id": "bzz-2", "date": "2025-08-31"}
    merged_dm, q_dm = merge_with_bzzoiro([of_row], [bzz_diff_date])
    assert merged_dm == []
    assert len(q_dm) == 1 and q_dm[0]["reason"] == "DATE_MISMATCH_REVIEW"


def test_v581_partial_recovery_and_current_season_freshness_guard(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api import advanced_match_analysis as v2_api
    from app.archive.bzzoiro_recovery import build_recovered_candidates
    from app.main import app
    from app.storage.r2 import parquet_bytes

    # 1. Partial recovery excludes only quarantined date-mismatch row and never mutates original Parquet
    orig_dir = tmp_path / "orig"
    rec_dir = tmp_path / "rec"
    p_dir = orig_dir / "season=2026-2027" / "league=de.bl1"
    p_dir.mkdir(parents=True)
    raw_rows = [
        _make_raw_bzz_row(provider_match_id="clean-1", league_id="5", season="1091",
                          kickoff_utc=datetime(2026, 11, 20, 19, 30, tzinfo=engine.cutoff_at.__globals__["ISTANBUL"]),
                          home_team="FC Bayern München", away_team="Hamburger SV",
                          home_provider_team_id=79, away_provider_team_id=96),
        _make_raw_bzz_row(provider_match_id="bad-date", league_id="5", season="1091",
                          kickoff_utc=datetime(2026, 12, 4, 19, 30, tzinfo=engine.cutoff_at.__globals__["ISTANBUL"]),
                          home_team="FC Bayern München", away_team="SC Paderborn 07",
                          home_provider_team_id=79, away_provider_team_id=1293),
    ]
    orig_bytes = parquet_bytes(raw_rows)
    (p_dir / "data.parquet").write_bytes(orig_bytes)

    import app.archive.bzzoiro_recovery as rec_mod
    monkeypatch.setattr(rec_mod, "read_analysis_archive", lambda *a, **k: [
        {"id": "of-1", "league": "de.bl1", "season": "2026-2027", "date": "2026-11-20",
         "home_team": "FC Bayern München", "away_team": "Hamburger SV", "regulation": (2, 0),
         "observed_at": datetime(2026, 11, 21, tzinfo=ISTANBUL)},
        {"id": "of-2", "league": "de.bl1", "season": "2026-2027", "date": "2026-12-05",
         "home_team": "FC Bayern München", "away_team": "SC Paderborn 07", "regulation": None,
         "observed_at": datetime(2026, 11, 28, tzinfo=ISTANBUL)},
    ])
    pkg = build_recovered_candidates(
        original_archive_dir=orig_dir, recovered_dir=rec_dir, store=InMemoryObjectStore(),
        targets=[("de.bl1", "2026-2027"), ("tr.1", "2026-2027")],
    )
    assert pkg["totals"]["partitions"] == 1
    assert pkg["totals"]["recovered_rows"] == 1
    assert pkg["totals"]["quarantined_rows"] == 1
    assert (p_dir / "data.parquet").read_bytes() == orig_bytes

    # 2. Current-season freshness guard: 2026-2027 mode=current with 0 2026-2027 matches must NOT report AVAILABLE
    stale_rows = [
        {"id": f"s-{i}", "date": f"2025-09-{i+1:02}", "league": "de.bl1", "season": "2025-2026",
         "home_team": "A", "away_team": "B", "regulation": (2, 0), "observed_at": datetime(2025, 10, 1, tzinfo=ISTANBUL)}
        for i in range(6)
    ]
    monkeypatch.setattr(v2_api, "load", lambda lg, se: stale_rows if se == "2025-2026" else [])
    client = TestClient(app)
    res = client.get("/api/v1/analysis/v2/team-form", params={"league": "de.bl1", "season": "2026-2027", "team": "A"})
    assert res.status_code == 200
    body = res.json()
    assert body["current_season_status"] == "STALE_NO_CURRENT_SEASON_MATCHES"
    assert body["status"] == "INSUFFICIENT_DATA"



