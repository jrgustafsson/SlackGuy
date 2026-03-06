"""Add source_url column to learnings table.

Revision ID: 001
Create Date: 2026-03-06
"""

from alembic import op
import sqlalchemy as sa

revision = "001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("learnings", sa.Column("source_url", sa.String(500), nullable=True))


def downgrade():
    op.drop_column("learnings", "source_url")
