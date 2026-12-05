"""Persist source observation and independent result proof."""
from alembic import op
import sqlalchemy as sa

revision = "0011_daily_result_evidence"
down_revision = "0010_active_statistics"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("active_matches", sa.Column("source_sha256", sa.String(64)))
    op.add_column("active_matches", sa.Column("source_observed_at", sa.DateTime(timezone=True)))
    op.add_column("match_results", sa.Column("verification_receipt", sa.JSON()))


def downgrade():
    op.drop_column("match_results", "verification_receipt")
    op.drop_column("active_matches", "source_observed_at")
    op.drop_column("active_matches", "source_sha256")
