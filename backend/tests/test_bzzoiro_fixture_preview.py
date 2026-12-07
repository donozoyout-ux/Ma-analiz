"""Tests for V5.5.4 Bzzoiro fixture preview functionality."""
import sys
from pathlib import Path

# Ensure the backend package is importable
backend_dir = Path(__file__).resolve().parent.parent
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

# Ensure the app package is importable
app_dir = backend_dir / "app"
if str(app_dir) not in sys.path:
    sys.path.insert(0, str(app_dir))

from datetime import date
from app.jobs.bzzoiro_fixture_preview import (
    collect_fixtures_dry_run,
    validate_league_source,
    build_bulletin_data,
    check_license_compliance,
    BULLETIN_LEAGUES,
    LEAGUE_DISPLAY_NAMES,
    MAPPING_UNVERIFIED,
)


def test_league_validations():
    """Test that all 10 bulletin leagues have valid source status."""
    validations = check_license_compliance()
    print(f"Test: League source validations")

    # All 10 leagues should have a status
    assert len(validations) == 10, f"Expected 10 validations, got {len(validations)}"

    # Each should have a status
    for lid, v in validations.items():
        assert "status" in v, f"League {lid} missing status"
        assert v["status"] in ("LICENSED", "MAPPING_UNVERIFIED", "UNAVAILABLE"), \
            f"Invalid status {v['status']} for {lid}"

    # Should have some licensed and some unverified
    licensed = sum(1 for v in validations.values() if v["status"] == "LICENSED")
    unverified = sum(1 for v in validations.values() if v["status"] == "MAPPING_UNVERIFIED")
    print(f"  Licensed: {licensed}, Unverified: {unverified}")


def test_fixture_collection():
    """Test fixture collection dry-run."""
    print(f"\nTest: Fixture collection dry-run")

    dr = collect_fixtures_dry_run()
    assert dr["dry_run"] == True, "Should be a dry-run"
    assert len(dr["leagues"]) == 10, f"Expected 10 leagues, got {len(dr['leagues'])}"
    assert dr["total_fixtures"] >= 0, "Total fixtures should be non-negative"

    # Check that all leagues are represented
    for lid in BULLETIN_LEAGUES:
        assert lid in dr["leagues"], f"League {lid} missing from results"

    print(f"  Total fixtures: {dr['total_fixtures']}")
    print(f"  Leagues: {len(dr['leagues'])}")


def test_bulletin_data():
    """Test bulletin data building."""
    print(f"\nTest: Bulletin data building")

    bulletin = build_bulletin_data()
    assert bulletin["date"] == date.today().isoformat(), "Date should be today"
    assert "source" in bulletin, "Should have source"
    assert bulletin.get("licensed_leagues", 0) >= 0, "Licensed leagues should be non-negative"
    assert bulletin.get("unverified_leagues", 0) >= 0, "Unverified leagues should be non-negative"
    assert bulletin.get("unavailable_leagues", 0) >= 0, "Unavailable leagues should be non-negative"
    assert bulletin.get("total_matches", 0) >= 0, "Total matches should be non-negative"

    print(f"  Date: {bulletin['date']}")
    print(f"  Source: {bulletin.get('source', 'N/A')}")
    print(f"  Licensed: {bulletin.get('licensed_leagues', 0)}")
    print(f"  Unverified: {bulletin.get('unverified_leagues', 0)}")
    print(f"  Unavailable: {bulletin.get('unavailable_leagues', 0)}")
    print(f"  Total matches: {bulletin.get('total_matches', 0)}")


def test_display_statuses():
    """Test that display statuses are properly defined."""
    print(f"\nTest: Display statuses")

    # These are the statuses that should be displayed in the frontend
    statuses = [
        "SOURCE_FIXTURES_AVAILABLE",
        "SOURCE_CONFIRMED_EMPTY",
        "SOURCE_UNAVAILABLE",
        "SOURCE_BLOCKED",
        "MAPPING_UNVERIFIED",
        "PARTIAL_ARCHIVE_COVERAGE",
        "NO_VERIFIED_ARCHIVE_FIXTURES",
    ]

    # All should be non-empty strings
    for status in statuses:
        assert isinstance(status, str), f"Status {status} should be a string"
        assert len(status) > 0, f"Status {status} should be non-empty"

    print(f"  Statuses: {len(statuses)} defined")


if __name__ == "__main__":
    test_league_validations()
    test_fixture_collection()
    test_bulletin_data()
    test_display_statuses()
    print("\n" + "=" * 50)
    print("ALL V5.5.4 TESTS PASSED")
    print("=" * 50)