"""Staged Alembic operations for a separately approved V3 ledger migration.

This module is outside the active revision chain. Assign a revision and review
operator permissions and publication evidence before enabling persistence.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB


def upgrade():
    op.create_table(
        "daily_prediction_v3_ledger",
        sa.Column("league", sa.String(16), primary_key=True),
        sa.Column("season", sa.String(9), primary_key=True),
        sa.Column("match_id", sa.String(200), primary_key=True),
        sa.Column("model_version", sa.String(80), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kickoff", sa.DateTime(timezone=True)),
        sa.Column("observation_cutoff", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_evidence", JSONB, nullable=False),
        sa.Column("training_ids", JSONB, nullable=False),
        sa.Column("probabilities", JSONB, nullable=False),
        sa.Column("publication_status", sa.String(24), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column("publication_receipt", sa.String(128), unique=True),
        sa.Column("actual_score", JSONB),
        sa.Column("evaluation_status", sa.String(32), nullable=False),
        sa.CheckConstraint("observation_cutoff <= created_at", name="v3_cutoff_before_creation"),
        sa.CheckConstraint(
            "(publication_status = 'UNPUBLISHED' AND published_at IS NULL AND publication_receipt IS NULL) OR "
            "(publication_status = 'PUBLISHED' AND kickoff IS NOT NULL AND published_at IS NOT NULL "
            "AND publication_receipt IS NOT NULL AND created_at <= published_at AND published_at < kickoff)",
            name="v3_proven_publication_order",
        ),
    )


def downgrade():
    op.drop_table("daily_prediction_v3_ledger")
