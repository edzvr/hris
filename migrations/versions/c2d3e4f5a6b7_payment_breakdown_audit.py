"""Store 13th-month, SIL and bonus portions and audit payment corrections."""

from alembic import op
import sqlalchemy as sa

revision = "c2d3e4f5a6b7"
down_revision = "b1c2d3e4f5a6"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("thirteenth_month_payments")}
    for name in ("thirteenth_amount", "sil_amount", "bonus_amount"):
        if name not in columns:
            op.add_column(
                "thirteenth_month_payments",
                sa.Column(name, sa.Numeric(12, 2), nullable=False, server_default="0"),
            )
    op.get_bind().execute(sa.text(
        "UPDATE thirteenth_month_payments SET thirteenth_amount = amount "
        "WHERE thirteenth_amount = 0 AND amount > 0"
    ))
    if "thirteenth_month_payment_revisions" not in inspector.get_table_names():
        op.create_table(
            "thirteenth_month_payment_revisions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("payment_id", sa.Integer(), sa.ForeignKey("thirteenth_month_payments.id"), nullable=False),
            sa.Column("previous_values", sa.Text(), nullable=False),
            sa.Column("corrected_values", sa.Text(), nullable=False),
            sa.Column("reason", sa.String(300), nullable=False),
            sa.Column("corrected_by", sa.Integer(), sa.ForeignKey("employees.id"), nullable=False),
            sa.Column("corrected_at", sa.DateTime(), nullable=False),
        )


def downgrade():
    if "thirteenth_month_payment_revisions" in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table("thirteenth_month_payment_revisions")
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("thirteenth_month_payments")}
    for name in ("bonus_amount", "sil_amount", "thirteenth_amount"):
        if name in columns:
            op.drop_column("thirteenth_month_payments", name)
