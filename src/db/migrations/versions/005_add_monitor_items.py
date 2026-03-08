"""Add monitor_items table for web monitoring deduplication.

Revision ID: 005
Create Date: 2026-03-08
"""

from alembic import op
from sqlalchemy import inspect
import sqlalchemy as sa

revision = "005"
down_revision = "004"
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    inspector = inspect(conn)

    if "monitor_items" not in inspector.get_table_names():
        op.create_table(
            "monitor_items",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("monitor_name", sa.String(100), nullable=False),
            sa.Column("external_id", sa.String(500), nullable=False),
            sa.Column("content_hash", sa.String(64), nullable=False),
            sa.Column("title", sa.String(500), nullable=True),
            sa.Column("url", sa.String(1000), nullable=True),
            sa.Column("relevance_score", sa.Float(), nullable=True),
            sa.Column("was_posted", sa.Boolean(), server_default="false"),
            sa.Column("learning_id", sa.Uuid(), nullable=True),
            sa.Column("first_seen", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index(
            "idx_monitor_items_name_extid",
            "monitor_items",
            ["monitor_name", "external_id"],
            unique=True,
        )
        op.create_index(
            "idx_monitor_items_monitor", "monitor_items", ["monitor_name"]
        )


def downgrade():
    op.drop_table("monitor_items")
