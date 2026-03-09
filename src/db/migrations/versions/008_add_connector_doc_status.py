"""Add sync_status and error_message to connector_documents.

Revision ID: 008
Create Date: 2026-03-09
"""

from alembic import op
from sqlalchemy import inspect
import sqlalchemy as sa

revision = "008"
down_revision = "007"
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    inspector = inspect(conn)

    if "connector_documents" in inspector.get_table_names():
        columns = [c["name"] for c in inspector.get_columns("connector_documents")]
        if "sync_status" not in columns:
            op.add_column(
                "connector_documents",
                sa.Column("sync_status", sa.String(20), server_default="synced", nullable=False),
            )
        if "error_message" not in columns:
            op.add_column(
                "connector_documents",
                sa.Column("error_message", sa.Text(), nullable=True),
            )


def downgrade():
    op.drop_column("connector_documents", "error_message")
    op.drop_column("connector_documents", "sync_status")
