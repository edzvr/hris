"""Add private medical assistance requests and supporting documents."""

from alembic import op
import sqlalchemy as sa

revision = "f0a1b2c3d4e5"
down_revision = "e9b0c1d2e3f4"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("medical_assistance_requests"):
        op.create_table(
            "medical_assistance_requests",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("employee_id", sa.Integer, sa.ForeignKey("employees.id"), nullable=False, index=True),
            sa.Column("category", sa.String(20), nullable=False),
            sa.Column("requested_amount", sa.Numeric(12, 2), nullable=False),
            sa.Column("approved_amount", sa.Numeric(12, 2)),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("approval_year", sa.Integer),
            sa.Column("submitted_at", sa.DateTime, nullable=False),
            sa.Column("reviewed_at", sa.DateTime),
            sa.Column("reviewed_by", sa.Integer, sa.ForeignKey("employees.id")),
            sa.Column("decision_note", sa.String(300)),
        )
    if not sa.inspect(bind).has_table("medical_assistance_documents"):
        op.create_table(
            "medical_assistance_documents",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("application_id", sa.Integer, sa.ForeignKey("medical_assistance_requests.id"), nullable=False, index=True),
            sa.Column("kind", sa.String(30), nullable=False),
            sa.Column("original_filename", sa.String(255), nullable=False),
            sa.Column("content_type", sa.String(30), nullable=False),
            sa.Column("sha256", sa.String(64), nullable=False),
            sa.Column("content", sa.LargeBinary, nullable=False),
        )


def downgrade():
    raise RuntimeError("Preserve medical assistance requests and documents.")
