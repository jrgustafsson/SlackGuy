"""Add task_runs table for scheduled task execution history.

Revision ID: 009
Create Date: 2026-03-12
"""

from alembic import op
from sqlalchemy import inspect
import sqlalchemy as sa

revision = "009"
down_revision = "008"
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    inspector = inspect(conn)

    if "task_runs" not in inspector.get_table_names():
        op.create_table(
            "task_runs",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("task_name", sa.String(100), nullable=False),
            sa.Column("ran_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("status", sa.String(20), nullable=True),
            sa.Column("alerted", sa.Boolean(), server_default="false"),
            sa.Column("summary", sa.Text(), nullable=True),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("tokens_used", sa.Integer(), server_default="0"),
        )
        op.create_index("idx_task_runs_name", "task_runs", ["task_name"])
        op.create_index("idx_task_runs_ran_at", "task_runs", ["ran_at"])


def downgrade():
    op.drop_table("task_runs")
