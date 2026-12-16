"""Store separate Christmas bonus proposals."""

from alembic import op
import sqlalchemy as sa

revision = "f8a9b0c1d2e3"
down_revision = "f7a8b9c0d1e2"
branch_labels = None
depends_on = None


def upgrade():
    if "thirteenth_month_christmas_bonuses" not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            "thirteenth_month_christmas_bonuses",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employees.id"), nullable=False),
            sa.Column("year", sa.Integer(), nullable=False),
            sa.Column("amount", sa.Numeric(12, 2), nullable=False),
            sa.Column("recorded_by", sa.Integer(), sa.ForeignKey("employees.id"), nullable=False),
            sa.Column("recorded_at", sa.DateTime(), nullable=False),
        )


def downgrade():
    if "thirteenth_month_christmas_bonuses" in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table("thirteenth_month_christmas_bonuses")
