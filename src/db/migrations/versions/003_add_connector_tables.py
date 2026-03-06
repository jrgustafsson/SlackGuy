"""Add connector_documents table and source_type column to learnings.

Revision ID: 003
Create Date: 2026-03-06
"""

from alembic import op
from sqlalchemy import inspect
import sqlalchemy as sa

revision = "003"
down_revision = "002"
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    inspector = inspect(conn)

    # Add source_type column to learnings (default "slack" for existing rows)
    columns = [col["name"] for col in inspector.get_columns("learnings")]
    if "source_type" not in columns:
        op.add_column(
            "learnings",
            sa.Column("source_type", sa.String(50), server_default="slack", nullable=True),
        )

    # Create connector_documents table
    if "connector_documents" not in inspector.get_table_names():
        op.create_table(
            "connector_documents",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("connector_name", sa.String(100), nullable=False),
            sa.Column("external_id", sa.String(500), nullable=False),
            sa.Column("external_url", sa.String(1000), nullable=True),
            sa.Column("title", sa.String(500), nullable=True),
            sa.Column("last_modified", sa.String(100), nullable=True),
            sa.Column("last_synced", sa.DateTime(timezone=True), nullable=True),
            sa.Column("learning_id", sa.Uuid(), nullable=True),
        )
        op.create_index(
            "idx_connector_docs_name_extid",
            "connector_documents",
            ["connector_name", "external_id"],
            unique=True,
        )
        op.create_index(
            "idx_connector_docs_connector", "connector_documents", ["connector_name"]
        )


def downgrade():
    op.drop_table("connector_documents")
    op.drop_column("learnings", "source_type")
