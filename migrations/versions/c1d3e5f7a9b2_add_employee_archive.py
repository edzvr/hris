"""Archive employee accounts without deleting their history."""

from alembic import op
import sqlalchemy as sa

revision = 'c1d3e5f7a9b2'
down_revision = 'f3b4c5d6e7f8'
branch_labels = None
depends_on = None


def upgrade():
    columns = {column['name'] for column in sa.inspect(op.get_bind()).get_columns('employees')}
    if 'is_archived' not in columns:
        op.add_column('employees', sa.Column('is_archived', sa.Boolean(), nullable=False, server_default=sa.false()))
    if 'archived_at' not in columns:
        op.add_column('employees', sa.Column('archived_at', sa.DateTime(), nullable=True))
    if 'registration_pending' not in columns:
        op.add_column('employees', sa.Column('registration_pending', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    raise RuntimeError('Preserve archived employee accounts and their history.')
