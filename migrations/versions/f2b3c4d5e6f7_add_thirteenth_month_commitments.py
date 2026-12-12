"""Store approved 13th-month minimums."""

from alembic import op
import sqlalchemy as sa

revision = "f2b3c4d5e6f7"
down_revision = "f1b2c3d4e5f6"
branch_labels = None
depends_on = None


def upgrade():
    if "thirteenth_month_commitments" not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            "thirteenth_month_commitments",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employees.id"), nullable=False),
            sa.Column("year", sa.Integer(), nullable=False),
            sa.Column("guaranteed_amount", sa.Numeric(12, 2), nullable=False),
            sa.Column("earned_basic_at_approval", sa.Numeric(12, 2), nullable=False),
            sa.Column("projected_days", sa.Integer(), nullable=False),
            sa.Column("projected_daily_rate", sa.Numeric(12, 2), nullable=False),
            sa.Column("as_of", sa.Date(), nullable=False),
            sa.Column("approved_by", sa.Integer(), sa.ForeignKey("employees.id"), nullable=False),
            sa.Column("approved_at", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("employee_id", "year"),
        )


def downgrade():
    if "thirteenth_month_commitments" in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table("thirteenth_month_commitments")
