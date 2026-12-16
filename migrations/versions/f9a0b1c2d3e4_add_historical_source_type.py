"""Distinguish prior payroll ledgers from pre-HRIS records."""

from alembic import op
import sqlalchemy as sa

revision = "f9a0b1c2d3e4"
down_revision = "f8a9b0c1d2e3"
branch_labels = None
depends_on = None


def upgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("thirteenth_month_historical_basis")}
    if "source_type" not in columns:
        op.add_column(
            "thirteenth_month_historical_basis",
            sa.Column("source_type", sa.String(24), nullable=False, server_default="pre_hris"),
        )


def downgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("thirteenth_month_historical_basis")}
    if "source_type" in columns:
        op.drop_column("thirteenth_month_historical_basis", "source_type")
