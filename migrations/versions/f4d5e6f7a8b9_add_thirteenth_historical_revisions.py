"""Audit corrections to separately sourced 13th-month basic pay."""

from alembic import op
import sqlalchemy as sa

revision = "f4d5e6f7a8b9"
down_revision = "f3c4d5e6f7a8"
branch_labels = None
depends_on = None


def upgrade():
    if "thirteenth_month_historical_revisions" not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            "thirteenth_month_historical_revisions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("basis_id", sa.Integer(), sa.ForeignKey("thirteenth_month_historical_basis.id"), nullable=False),
            sa.Column("previous_values", sa.Text(), nullable=False),
            sa.Column("corrected_values", sa.Text(), nullable=False),
            sa.Column("reason", sa.String(300), nullable=False),
            sa.Column("corrected_by", sa.Integer(), sa.ForeignKey("employees.id"), nullable=False),
            sa.Column("corrected_at", sa.DateTime(), nullable=False),
        )


def downgrade():
    if "thirteenth_month_historical_revisions" in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table("thirteenth_month_historical_revisions")
