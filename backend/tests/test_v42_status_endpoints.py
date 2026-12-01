"""Contract tests for the V4.2 status endpoints: fixture-status and pipeline-status.
Offline only; no DB/R2 write, no network, no secrets.
"""
from app.api import routes


def test_fixture_status_contract():
    report = routes.fixture_status()
    assert report["status"] == "OK"
    assert report["count"] == 7
    league_ids = {l["league_id"] for l in report["leagues"]}
    assert {"de.bl1", "en.pl", "es.1", "it.1", "fr.1", "be.1", "tr.sl"} <= league_ids
    de = next(l for l in report["leagues"] if l["league_id"] == "de.bl1")
    assert de["season"] == "2026-2027"
    assert de["source_license"] == "ODbL-1.0"
    assert de["odds_blocked"] is True
    for l in report["leagues"]:
        assert l["sql_ingest"] == "NOT_VERIFIED"
        assert l["independent_final"] == "NOT_VERIFIED"
        assert l["r2_archived"] == "NOT_VERIFIED"
        assert l["source_license"] in {"ODbL-1.0", "NOT_VERIFIED", "BLOCKED_SOURCE_LICENSE"}
    assert next(l for l in report["leagues"] if l["league_id"] == "tr.sl")["source_license"] == "BLOCKED_SOURCE_LICENSE"
    assert "BLOCKED" in report["odds_blocked_note"]


def test_pipeline_status_contract():
    report = routes.pipeline_status()
    assert report["status"] == "NOT_VERIFIED"
    assert report["dry_run_default"] is True
    assert report["auto_delete_enabled"] is False
    assert report["odds_blocked"] is True
    stage_names = {s["name"] for s in report["stages"]}
    assert {"Fixture Sync", "PostgreSQL Ingest", "Independent FINAL",
            "R2 Verified Archive", "History API", "Match Analysis"} <= stage_names
    for s in report["stages"]:
        assert s["status"] in {"PASS", "BLOCKED", "NOT_VERIFIED", "NOT_AVAILABLE"}
        assert "source" in s
    assert next(s for s in report["stages"] if s["name"] == "Fixture Sync")["status"] == "NOT_VERIFIED"
    # A pipeline stage without evidence must not be VERIFIED.
    assert not any(s["status"] == "VERIFIED" for s in report["stages"])
