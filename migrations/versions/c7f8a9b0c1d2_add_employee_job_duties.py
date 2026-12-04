"""Add per-employee job duties drafts and published snapshots."""

from alembic import op
import sqlalchemy as sa

revision = "c7f8a9b0c1d2"
down_revision = "b6e7f8a9b0c1"
branch_labels = None
depends_on = None


def upgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("employees")}
    for name, column_type in (
        ("job_duties_draft", sa.Text()),
        ("job_duties_draft_title", sa.String(150)),
        ("job_duties_published", sa.Text()),
        ("job_duties_published_title", sa.String(150)),
    ):
        if name not in columns:
            op.add_column("employees", sa.Column(name, column_type, nullable=True))


def downgrade():
    raise RuntimeError("Preserve employee job duties.")
