"""Track manually edited HR document drafts."""

from alembic import op
import sqlalchemy as sa

revision = "b6e7f8a9b0c1"
down_revision = "a5d6e7f8g9h0"
branch_labels = None
depends_on = None


def upgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("hr_documents")}
    if "draft_edited" not in columns:
        op.add_column(
            "hr_documents",
            sa.Column("draft_edited", sa.Boolean(), nullable=False, server_default=sa.false()),
        )


def downgrade():
    raise RuntimeError("Preserve manually edited HR document drafts.")
