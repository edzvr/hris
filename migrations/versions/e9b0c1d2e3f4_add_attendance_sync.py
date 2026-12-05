"""Persist offline attendance receipts and the clock-in rule activation date."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from alembic import op
import sqlalchemy as sa

revision = "e9b0c1d2e3f4"
down_revision = "d8a9b0c1d2e3"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("attendance_sync_events"):
        op.create_table(
            "attendance_sync_events",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("employee_id", sa.Integer, sa.ForeignKey("employees.id"), nullable=False),
            sa.Column("kind", sa.String(20), nullable=False),
            sa.Column("payload_hash", sa.String(64), nullable=False),
            sa.Column("response_json", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
        )
    if not inspector.has_table("attendance_rule_settings"):
        op.create_table(
            "attendance_rule_settings",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("block_from_date", sa.Date(), nullable=False),
        )
    settings = sa.table(
        "attendance_rule_settings",
        sa.column("id", sa.Integer),
        sa.column("block_from_date", sa.Date),
    )
    if bind.execute(sa.select(settings.c.id).where(settings.c.id == 1)).first() is None:
        start = datetime.now(ZoneInfo("Asia/Manila")).date() + timedelta(days=1)
        bind.execute(settings.insert().values(id=1, block_from_date=start))


def downgrade():
    raise RuntimeError("Preserve offline attendance receipts and rule activation history.")
