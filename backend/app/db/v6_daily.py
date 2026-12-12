"""Operational V6 tables. Prediction and settlement rows survive active retention."""
from sqlalchemy import (
    Boolean, CheckConstraint, Column, Date, DateTime, ForeignKey, Identity, Index,
    Integer, MetaData, String, Table, Text, UniqueConstraint, text,
)
from sqlalchemy.dialects.postgresql import JSONB

metadata = MetaData()
matches = Table(
    "v6_daily_matches", metadata,
    Column("id", String(64), primary_key=True),
    Column("league", String(32), nullable=False),
    Column("season", String(9), nullable=False),
    Column("home", Text, nullable=False),
    Column("away", Text, nullable=False),
    Column("home_identity", Text, nullable=False),
    Column("away_identity", Text, nullable=False),
    Column("kickoff", DateTime(timezone=True), nullable=False, index=True),
    Column("status", String(20), nullable=False),
    Column("first_seen", DateTime(timezone=True), nullable=False),
    Column("last_seen", DateTime(timezone=True), nullable=False),
    Column("sources", JSONB, nullable=False),
    Column("statistics", JSONB, nullable=False),
    Column("technical_checked_at", DateTime(timezone=True)),
    Column("final", JSONB(none_as_null=True)),
    Column("verified_at", DateTime(timezone=True)),
    Column("quarantine", JSONB(none_as_null=True)),
    Column("archive", JSONB(none_as_null=True)),
    Column("archive_pending", Boolean, nullable=False, server_default=text("false")),
    UniqueConstraint("league", "season", "home_identity", "away_identity", "kickoff"),
)
aliases = Table(
    "v6_daily_source_ids", metadata,
    Column("source", String(24), primary_key=True),
    Column("source_id", String(80), primary_key=True),
    Column("match_id", ForeignKey(matches.c.id, ondelete="CASCADE"), nullable=False, index=True),
    UniqueConstraint("source", "match_id"),
)
predictions = Table(
    "v6_daily_predictions", metadata,
    Column("match_id", String(64), primary_key=True),
    Column("model", String(100), primary_key=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("kickoff", DateTime(timezone=True), nullable=False, index=True),
    Column("data_sha256", String(64), nullable=False),
    Column("cutoff", Date, nullable=False),
    Column("output", JSONB, nullable=False),
    Column("publishable", Boolean, nullable=False),
    Column("sufficiency", JSONB, nullable=False),
    CheckConstraint("created_at < kickoff"),
    CheckConstraint("data_sha256 ~ '^[a-f0-9]{64}$'"),
)
grades = Table(
    "v6_daily_prediction_grades", metadata,
    Column("match_id", String(64), primary_key=True),
    Column("model", String(100), primary_key=True),
    Column("market", String(40), primary_key=True),
    Column("actual", Integer, nullable=False),
    Column("final_sha256", String(64), nullable=False),
)
runs = Table(
    "v6_daily_runs", metadata,
    Column("id", Integer, Identity(), primary_key=True),
    Column("job", String(32), nullable=False),
    Column("day", Date, nullable=False),
    Column("started_at", DateTime(timezone=True), nullable=False),
    Column("finished_at", DateTime(timezone=True)),
    Column("status", String(20), nullable=False),
    Column("report", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
)
Index("ix_v6_run_job_day_id", runs.c.job, runs.c.day, runs.c.id.desc())

fixture_batches = Table(
    "v6_daily_fixture_batches", metadata,
    Column("id", Integer, Identity(), primary_key=True),
    Column("collected_at", DateTime(timezone=True), nullable=False),
    Column("last_day", Date, nullable=False),
    Column("observations", JSONB, nullable=False),
    Column("applied_at", DateTime(timezone=True)),
)
Index("ix_v6_fixture_batches_pending", fixture_batches.c.id, postgresql_where=fixture_batches.c.applied_at.is_(None))

GUARD_PREDICTIONS = """
CREATE FUNCTION v6_guard_prediction() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE fixture record;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'V6_PREDICTION_IMMUTABLE';
    END IF;
    SELECT kickoff, status, quarantine INTO fixture FROM v6_daily_matches
        WHERE id = NEW.match_id FOR UPDATE;
    NEW.created_at := clock_timestamp();
    IF NOT FOUND OR fixture.status <> 'SCHEDULED' OR fixture.quarantine IS NOT NULL
        OR NOT isfinite(fixture.kickoff) OR fixture.kickoff <> NEW.kickoff
        OR NEW.created_at >= fixture.kickoff
        OR NEW.cutoff > (NEW.created_at AT TIME ZONE 'Europe/Istanbul')::date THEN
        RAISE EXCEPTION 'V6_PREDICTION_KICKOFF_OR_STATUS';
    END IF;
    RETURN NEW;
END
$$
"""
PREDICTION_TRIGGER = """
CREATE TRIGGER v6_prediction_guard BEFORE INSERT OR UPDATE OR DELETE ON v6_daily_predictions
FOR EACH ROW EXECUTE FUNCTION v6_guard_prediction()
"""
