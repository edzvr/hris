"""Add archive tracking to HR documents.

Revision ID: a5d6e7f8g9h0
Revises: z4c5d6e7f8g9, c1d3e5f7a9b2
"""

from alembic import op
import sqlalchemy as sa


revision = "a5d6e7f8g9h0"
down_revision = ("z4c5d6e7f8g9", "c1d3e5f7a9b2")
branch_labels = None
depends_on = None


def upgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("hr_documents")}
    if "archived_at" not in columns:
        op.add_column("hr_documents", sa.Column("archived_at", sa.DateTime(), nullable=True))


def downgrade():
    raise RuntimeError("Preserve archived HR document records.")
