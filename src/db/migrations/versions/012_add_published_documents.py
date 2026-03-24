"""Add published_documents table for collaborative SharePoint document publishing.

Revision ID: 012
Create Date: 2026-03-24
"""

from alembic import op
from sqlalchemy import inspect
import sqlalchemy as sa

revision = "012"
down_revision = "011"
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    inspector = inspect(conn)

    if "published_documents" not in inspector.get_table_names():
        op.create_table(
            "published_documents",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("topic", sa.String(500), nullable=False),
            sa.Column("connector_name", sa.String(100), nullable=False),
            sa.Column("drive_id", sa.String(200), nullable=False),
            sa.Column("file_path", sa.String(1000), nullable=False),
            sa.Column("sharepoint_item_id", sa.String(500), nullable=True),
            sa.Column("web_url", sa.String(2000), nullable=True),
            sa.Column("content_hash", sa.String(64), nullable=False),
            sa.Column("last_published", sa.DateTime(timezone=True), nullable=False),
            sa.Column("auto_refresh", sa.Boolean(), server_default="false"),
            sa.Column("refresh_interval_hours", sa.Integer(), server_default="24"),
            sa.Column("created_by", sa.String(50), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
            ),
        )
        op.create_index("idx_published_docs_topic", "published_documents", ["topic"])
        op.create_index(
            "idx_published_docs_connector_path",
            "published_documents",
            ["connector_name", "file_path"],
            unique=True,
        )


def downgrade():
    op.drop_table("published_documents")
