"""Publication timing in a transaction-local test ledger. No active migration is applied."""
from datetime import timedelta
import os
from urllib.parse import urlsplit

import pytest
from sqlalchemy import create_engine, text

from app.analysis.prediction_publication import publication_matches, publish_isolated
from app.analysis.r2_match_analysis import ISTANBUL
from app.api.daily_prediction import build_feed
from app.jobs.daily_prediction_worker import prediction_key
from app.jobs.es_en_season_r2 import archive_verified
from app.jobs.daily_analysis_snapshot import canonical
from app.jobs.european_league_r2 import source_for
from app.storage.r2 import InMemoryObjectStore


def test_publication_clock_idempotency_and_feed_postgres():
    url = os.environ.get("DAILY_ANALYSIS_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Dedicated loopback PostgreSQL database was not configured")
    parsed = urlsplit(url)
    assert parsed.scheme == "postgresql+psycopg"
    assert parsed.hostname in {"127.0.0.1", "localhost"} and parsed.path == "/daily_analysis_ci"
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            assert conn.scalar(text("SELECT current_database()")) == "daily_analysis_ci"
            conn.execute(text("""
                CREATE TEMP TABLE daily_prediction_v3_ledger (
                    league text, season text, match_id text, model_version text, created_at timestamptz,
                    kickoff timestamptz, observation_cutoff timestamptz, source_evidence jsonb,
                    training_ids jsonb, probabilities jsonb, publication_status text, published_at timestamptz,
                    publication_receipt text, evaluation_status text,
                    PRIMARY KEY (league, season, match_id, model_version))
            """))
            now = conn.scalar(text("SELECT clock_timestamp()"))
            # Pick any session time in the same season; midnight is handled by taking the kickoff's local day.
            kickoff = now + timedelta(minutes=10)
            day = kickoff.astimezone(ISTANBUL).date()
            year = day.year - (day.month < 7)
            season = f"{year}-{year + 1}"
            pin = source_for("de.bl1", season)
            def record(match_id, start):
                return {"match_id": match_id, "league": "de.bl1", "season": season,
                        "home_team": "Offline A", "away_team": "Offline B", "day": day.isoformat(),
                        "source": {"licence": pin.licence, "revision": pin.revision, "source_url": pin.url,
                                   "licence_url": pin.licence_url,
                                   "observed_at": (now - timedelta(hours=4)).isoformat()},
                        "model_version": "fixture-model", "input_sha256": "a" * 64, "training_ids": ["fixture-1"],
                        "kickoff": start.isoformat(), "historical": False,
                        "created_at": (now - timedelta(minutes=2)).isoformat(),
                        "cutoff": (now - timedelta(minutes=3)).isoformat(),
                        "publication_status": "UNPUBLISHED",
                        "ai": {"status": "AI_UNAVAILABLE"},
                        "forecast": {"status": "CALIBRATED", "probabilities": {"BTTS": {"YES": .6, "NO": .4}},
                                     "coverage": {"league": 160, "home": 10, "away": 10},
                                     "calibration": {"markets": {"BTTS": {"passed": True}}}}}

            store = InMemoryObjectStore()
            def install(row):
                key = prediction_key(day, row["match_id"], row["model_version"], row["input_sha256"])
                receipt = archive_verified(store, key, canonical(row), "application/json")
                return key, receipt["sha256"]

            candidate = record("candidate", kickoff)
            key, checksum = install(candidate)
            first = publish_isolated(conn, store, key, checksum)
            assert first == publish_isolated(conn, store, key, checksum)
            assert conn.scalar(text("SELECT count(*) FROM pg_temp.daily_prediction_v3_ledger")) == 1

            late_key, late_checksum = install(record("already-started", now - timedelta(seconds=1)))
            with pytest.raises(ValueError, match="PREMATCH_PROOF_REQUIRED"):
                publish_isolated(conn, store, late_key, late_checksum)
            receipt = first["publication_receipt"]
            feed_time = first["published_at"] + timedelta(seconds=1)
            readback = build_feed(store, day, feed_time, {receipt: first}, ai_configured=False)
            assert not readback["published"]
            confirmed = {**first, "committed_at": feed_time}
            assert publication_matches(confirmed, key, checksum, candidate, feed_time,
                                       archived_at=store.head_object(key).last_modified, require_commit=True)
            readback = build_feed(store, day, feed_time, {receipt: confirmed}, ai_configured=False)
            assert readback["published"][0]["match_id"] == "candidate"
            forged = {**confirmed, "committed_at": kickoff + timedelta(seconds=1)}
            assert not build_feed(store, day, kickoff + timedelta(seconds=2), {receipt: forged},
                                  ai_configured=False)["published"]
    finally:
        engine.dispose()

def test_captured_snapshot_uses_existing_isolated_postgres_ledger():
    from datetime import datetime

    from app.analysis import daily_prediction as model, prematch_evidence as evidence
    from app.analysis.r2_match_analysis import cutoff_at
    from test_prematch_evidence import captured_report, history, timed

    url = os.environ.get("DAILY_ANALYSIS_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Dedicated loopback PostgreSQL database was not configured")
    parsed = urlsplit(url)
    assert parsed.scheme == "postgresql+psycopg"
    assert parsed.hostname in {"127.0.0.1", "localhost"} and parsed.path == "/daily_analysis_ci"
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            assert conn.scalar(text("SELECT current_database()")) == "daily_analysis_ci"
            conn.execute(text("""
                CREATE TEMP TABLE daily_prediction_v3_ledger (
                    league text, season text, match_id text, model_version text, created_at timestamptz,
                    kickoff timestamptz, observation_cutoff timestamptz, source_evidence jsonb,
                    training_ids jsonb, probabilities jsonb, publication_status text, published_at timestamptz,
                    publication_receipt text, evaluation_status text,
                    PRIMARY KEY (league, season, match_id, model_version))
            """))
            clock = lambda: datetime.now(ISTANBUL)
            start = clock() + timedelta(minutes=10)
            day = start.date()
            season = f"{day.year - (day.month < 7)}-{day.year + (day.month >= 7)}"
            cutoff = min(cutoff_at(day), cutoff_at(clock().date()))
            fixture = {**timed(start), "season": season, "source_observed_at": (clock() - timedelta(minutes=1)).isoformat()}
            if season != "2026-2027":
                pytest.skip("Fixture adapter approves only 2026–27")
            pin = source_for("de.bl1", season)
            rows = history()
            for i, row in enumerate(rows):
                old = cutoff - timedelta(days=2 + i % 20)
                if old.date() < datetime.fromisoformat(f"{season[:4]}-07-01").date():
                    pytest.skip("Current season has not reached the fixture history window")
                row.update(date=old.date().isoformat(), season=season, source_url=pin.url, observed_at=old)
                row["history_proof"]["observed_at"] = old.isoformat()
            calibration = captured_report(cutoff, passes=True)
            calibration.update(training_start=(cutoff - timedelta(days=45)).date().isoformat(),
                               training_end=(cutoff - timedelta(days=31)).date().isoformat(),
                               holdout_start=(cutoff - timedelta(days=30)).date().isoformat(),
                               holdout_end=(cutoff - timedelta(days=3)).date().isoformat(),
                               available_at=(cutoff - timedelta(days=1)).isoformat())
            output = InMemoryObjectStore()
            snapshot = evidence.make_snapshot(fixture, rows, cutoff=cutoff, calibration=calibration, clock=clock)
            snapshot, receipt, _ = evidence.save_snapshot(output, snapshot, clock=clock)
            record = evidence.projection(snapshot, receipt)
            key = prediction_key(day, fixture["id"], model.VERSION, record["input_sha256"])
            saved = archive_verified(output, key, canonical(record), "application/json")
            published = publish_isolated(conn, output, key, saved["sha256"])
            assert published["source_evidence"]["input_sha256"] == snapshot["input_sha256"]
            assert published["publication_status"] == "PUBLISHED"
            assert publish_isolated(conn, output, key, saved["sha256"]) == published
            assert conn.scalar(text("SELECT count(*) FROM pg_temp.daily_prediction_v3_ledger")) == 1
    finally:
        engine.dispose()
