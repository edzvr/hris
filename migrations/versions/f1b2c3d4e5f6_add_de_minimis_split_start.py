"""Add an employee-specific de minimis split start date."""

from alembic import op
import sqlalchemy as sa

revision = "f1b2c3d4e5f6"
down_revision = "f0a1b2c3d4e5"
branch_labels = None
depends_on = None


def upgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("employees")}
    if "de_minimis_split_start" not in columns:
        op.add_column("employees", sa.Column("de_minimis_split_start", sa.Date(), nullable=True))


def downgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("employees")}
    if "de_minimis_split_start" in columns:
        op.drop_column("employees", "de_minimis_split_start")
