"""Store provisional 13th-month targets separately from earned amounts."""

from alembic import op
import sqlalchemy as sa

revision = "f5d6e7f8a9b0"
down_revision = "f4d5e6f7a8b9"
branch_labels = None
depends_on = None


def upgrade():
    if "thirteenth_month_provisional_targets" not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            "thirteenth_month_provisional_targets",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employees.id"), nullable=False),
            sa.Column("year", sa.Integer(), nullable=False),
            sa.Column("target_amount", sa.Numeric(12, 2), nullable=False),
            sa.Column("is_pending", sa.Boolean(), nullable=False),
            sa.Column("note", sa.String(300), nullable=False),
            sa.Column("recorded_by", sa.Integer(), sa.ForeignKey("employees.id"), nullable=False),
            sa.Column("recorded_at", sa.DateTime(), nullable=False),
        )


def downgrade():
    if "thirteenth_month_provisional_targets" in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table("thirteenth_month_provisional_targets")
