"""Distinguish unused SIL conversion from unpaid used leave."""

from alembic import op
import sqlalchemy as sa

revision = "f7a8b9c0d1e2"
down_revision = "f6e7f8a9b0c1"
branch_labels = None
depends_on = None


def upgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("thirteenth_month_sil_proposals")}
    if "kind" not in columns:
        op.add_column(
            "thirteenth_month_sil_proposals",
            sa.Column("kind", sa.String(24), nullable=False, server_default="cash_conversion"),
        )


def downgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("thirteenth_month_sil_proposals")}
    if "kind" in columns:
        op.drop_column("thirteenth_month_sil_proposals", "kind")
