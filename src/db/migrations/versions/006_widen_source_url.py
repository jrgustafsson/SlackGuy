"""Widen source_url columns to support long URLs (e.g. Google News RSS).

Revision ID: 006
Create Date: 2026-03-08
"""

from alembic import op
import sqlalchemy as sa

revision = "006"
down_revision = "005"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column(
        "learnings",
        "source_url",
        type_=sa.String(2000),
        existing_type=sa.String(500),
        existing_nullable=True,
    )


def downgrade():
    op.alter_column(
        "learnings",
        "source_url",
        type_=sa.String(500),
        existing_type=sa.String(2000),
        existing_nullable=True,
    )
