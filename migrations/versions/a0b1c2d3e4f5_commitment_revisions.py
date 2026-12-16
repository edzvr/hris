"""Audit increases to approved 13th-month minimums."""

from alembic import op
import sqlalchemy as sa

revision = "a0b1c2d3e4f5"
down_revision = "f9a0b1c2d3e4"
branch_labels = None
depends_on = None


def upgrade():
    if "thirteenth_month_commitment_revisions" not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            "thirteenth_month_commitment_revisions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("commitment_id", sa.Integer(), sa.ForeignKey("thirteenth_month_commitments.id"), nullable=False),
            sa.Column("previous_values", sa.Text(), nullable=False),
            sa.Column("new_amount", sa.Numeric(12, 2), nullable=False),
            sa.Column("review_warnings", sa.Text(), nullable=False),
            sa.Column("document_id", sa.String(32), nullable=False),
            sa.Column("approved_by", sa.Integer(), sa.ForeignKey("employees.id"), nullable=False),
            sa.Column("approved_at", sa.DateTime(), nullable=False),
        )


def downgrade():
    if "thirteenth_month_commitment_revisions" in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table("thirteenth_month_commitment_revisions")
