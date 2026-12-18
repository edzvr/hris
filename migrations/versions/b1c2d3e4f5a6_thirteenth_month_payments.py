"""Record actual 13th-month payments backed by signed acknowledgment lists."""

from alembic import op
import sqlalchemy as sa

revision = "b1c2d3e4f5a6"
down_revision = "a0b1c2d3e4f5"
branch_labels = None
depends_on = None


def upgrade():
    if "thirteenth_month_payments" not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            "thirteenth_month_payments",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employees.id"), nullable=False),
            sa.Column("commitment_id", sa.Integer(), sa.ForeignKey("thirteenth_month_commitments.id"), nullable=False),
            sa.Column("year", sa.Integer(), nullable=False),
            sa.Column("amount", sa.Numeric(12, 2), nullable=False),
            sa.Column("paid_date", sa.Date(), nullable=False),
            sa.Column("source_reference", sa.String(200), nullable=False),
            sa.Column("recorded_by", sa.Integer(), sa.ForeignKey("employees.id"), nullable=False),
            sa.Column("recorded_at", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("employee_id", "year"),
        )


def downgrade():
    if "thirteenth_month_payments" in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table("thirteenth_month_payments")
