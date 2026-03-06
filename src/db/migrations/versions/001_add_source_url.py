"""Add source_url column to learnings table.

Revision ID: 001
Create Date: 2026-03-06
"""

from alembic import op
from sqlalchemy import inspect
import sqlalchemy as sa

revision = "001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    inspector = inspect(conn)
    columns = [c["name"] for c in inspector.get_columns("learnings")]
    if "source_url" not in columns:
        op.add_column("learnings", sa.Column("source_url", sa.String(500), nullable=True))


def downgrade():
    op.drop_column("learnings", "source_url")
