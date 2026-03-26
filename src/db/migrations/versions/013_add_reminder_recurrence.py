"""Add recurrence and target columns to reminders table for recurring and channel reminders.

Revision ID: 013
Create Date: 2026-03-25
"""

from alembic import op
from sqlalchemy import inspect
import sqlalchemy as sa

revision = "013"
down_revision = "012"
branch_labels = None
depends_on = None


def _column_exists(conn, table, column):
    inspector = inspect(conn)
    columns = [c["name"] for c in inspector.get_columns(table)]
    return column in columns


def upgrade():
    conn = op.get_bind()

    if not _column_exists(conn, "reminders", "recurrence"):
        op.add_column("reminders", sa.Column("recurrence", sa.String(100), nullable=True))

    if not _column_exists(conn, "reminders", "target"):
        op.add_column(
            "reminders",
            sa.Column("target", sa.String(10), nullable=False, server_default="dm"),
        )


def downgrade():
    try:
        op.drop_column("reminders", "target")
    except Exception:
        pass
    try:
        op.drop_column("reminders", "recurrence")
    except Exception:
        pass
