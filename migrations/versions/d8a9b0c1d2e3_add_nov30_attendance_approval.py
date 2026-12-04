"""Track admin review of November 30, 2026 attendance."""

from alembic import op
import sqlalchemy as sa

revision = "d8a9b0c1d2e3"
down_revision = "c7f8a9b0c1d2"
branch_labels = None
depends_on = None


def upgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("attendances")}
    if "nov30_work_approved" not in columns:
        op.add_column(
            "attendances",
            sa.Column(
                "nov30_work_approved",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
        )
    if "nov30_work_approved_by" not in columns:
        op.add_column(
            "attendances",
            sa.Column(
                "nov30_work_approved_by",
                sa.Integer(),
                nullable=True,
            ),
        )
    if "nov30_work_approved_at" not in columns:
        op.add_column(
            "attendances",
            sa.Column("nov30_work_approved_at", sa.DateTime(), nullable=True),
        )


def downgrade():
    raise RuntimeError("Preserve November 30 attendance approval history.")
