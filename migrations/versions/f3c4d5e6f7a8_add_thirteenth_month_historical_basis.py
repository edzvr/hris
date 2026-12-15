"""Store separately sourced historical 13th-month basic pay."""

from alembic import op
import sqlalchemy as sa

revision = "f3c4d5e6f7a8"
down_revision = "f2b3c4d5e6f7"
branch_labels = None
depends_on = None


def upgrade():
    if "thirteenth_month_historical_basis" not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            "thirteenth_month_historical_basis",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employees.id"), nullable=False),
            sa.Column("year", sa.Integer(), nullable=False),
            sa.Column("period_start", sa.Date(), nullable=False),
            sa.Column("period_end", sa.Date(), nullable=False),
            sa.Column("basic_pay", sa.Numeric(12, 2), nullable=False),
            sa.Column("recorded_days", sa.Numeric(6, 2), nullable=False),
            sa.Column("source_reference", sa.String(200), nullable=False),
            sa.Column("review_note", sa.String(300), nullable=False),
            sa.Column("recorded_by", sa.Integer(), sa.ForeignKey("employees.id"), nullable=False),
            sa.Column("recorded_at", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("employee_id", "year"),
        )


def downgrade():
    if "thirteenth_month_historical_basis" in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table("thirteenth_month_historical_basis")
