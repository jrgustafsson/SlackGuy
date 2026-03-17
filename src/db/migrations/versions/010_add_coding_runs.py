"""Add coding_runs table for Claude Code coding task execution history.

Revision ID: 010
Create Date: 2026-03-17
"""

from alembic import op
from sqlalchemy import inspect
import sqlalchemy as sa

revision = "010"
down_revision = "009"
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    inspector = inspect(conn)

    if "coding_runs" not in inspector.get_table_names():
        op.create_table(
            "coding_runs",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("task_name", sa.String(100), nullable=False),
            sa.Column("work_item_id", sa.Integer(), nullable=False),
            sa.Column("work_item_title", sa.String(500), nullable=True),
            sa.Column("ran_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("status", sa.String(20), nullable=True),
            sa.Column("branch_name", sa.String(200), nullable=True),
            sa.Column("pr_url", sa.String(500), nullable=True),
            sa.Column("files_changed", sa.Integer(), server_default="0"),
            sa.Column("duration_seconds", sa.Integer(), server_default="0"),
            sa.Column("claude_output", sa.Text(), nullable=True),
            sa.Column("error_message", sa.Text(), nullable=True),
        )
        op.create_index("idx_coding_runs_task_name", "coding_runs", ["task_name"])
        op.create_index("idx_coding_runs_ran_at", "coding_runs", ["ran_at"])
        op.create_index("idx_coding_runs_work_item", "coding_runs", ["work_item_id"])


def downgrade():
    op.drop_table("coding_runs")
