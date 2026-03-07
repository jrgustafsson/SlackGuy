"""Widen graphiti_ep_id column to support comma-separated episode IDs.

Revision ID: 004
Create Date: 2026-03-07
"""

from alembic import op
import sqlalchemy as sa

revision = "004"
down_revision = "003"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column(
        "learnings",
        "graphiti_ep_id",
        type_=sa.String(500),
        existing_type=sa.String(200),
        existing_nullable=True,
    )


def downgrade():
    op.alter_column(
        "learnings",
        "graphiti_ep_id",
        type_=sa.String(200),
        existing_type=sa.String(500),
        existing_nullable=True,
    )
