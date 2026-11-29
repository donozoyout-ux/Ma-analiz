"""Join prediction evidence and historical statistics without rewriting either chain."""
revision = "0013_ledger_discipline_merge"
down_revision = ("0012_prediction_evidence", "0011_historical_discipline")
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    # Splits version metadata only. Parent downgrades protect nonempty tables.
    pass
