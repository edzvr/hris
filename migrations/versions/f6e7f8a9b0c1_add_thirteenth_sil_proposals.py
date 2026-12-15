"""Store separately reviewed SIL cash-conversion proposals."""

from alembic import op
import sqlalchemy as sa

revision = "f6e7f8a9b0c1"
down_revision = "f5d6e7f8a9b0"
branch_labels = None
depends_on = None


def upgrade():
    if "thirteenth_month_sil_proposals" not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            "thirteenth_month_sil_proposals",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employees.id"), nullable=False),
            sa.Column("year", sa.Integer(), nullable=False),
            sa.Column("days", sa.Numeric(6, 2), nullable=False),
            sa.Column("daily_rate", sa.Numeric(12, 2), nullable=False),
            sa.Column("note", sa.String(300), nullable=False),
            sa.Column("recorded_by", sa.Integer(), sa.ForeignKey("employees.id"), nullable=False),
            sa.Column("recorded_at", sa.DateTime(), nullable=False),
        )


def downgrade():
    if "thirteenth_month_sil_proposals" in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table("thirteenth_month_sil_proposals")
