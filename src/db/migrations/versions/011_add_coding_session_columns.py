"""Add interactive session columns to coding_runs table.

Revision ID: 011
Create Date: 2026-03-17
"""

from alembic import op
import sqlalchemy as sa

revision = "011"
down_revision = "010"
branch_labels = None
depends_on = None


from sqlalchemy import inspect


def _column_exists(conn, table, column):
    inspector = inspect(conn)
    columns = [c["name"] for c in inspector.get_columns(table)]
    return column in columns


def upgrade():
    conn = op.get_bind()

    new_columns = [
        ("session_id", sa.String(200)),
        ("conversation_state", sa.String(20)),
        ("slack_channel_id", sa.String(50)),
        ("slack_thread_ts", sa.String(50)),
        ("worktree_path", sa.String(500)),
        ("iteration_count", sa.Integer(), "0"),
        ("last_activity_at", sa.DateTime(timezone=True)),
        ("project", sa.String(100)),
        ("repo", sa.String(100)),
    ]

    for col_def in new_columns:
        name = col_def[0]
        col_type = col_def[1]
        server_default = col_def[2] if len(col_def) > 2 else None

        if not _column_exists(conn, "coding_runs", name):
            kwargs = {"nullable": True}
            if server_default is not None:
                kwargs["server_default"] = server_default
            op.add_column("coding_runs", sa.Column(name, col_type, **kwargs))

    # Add indexes (skip if they already exist)
    inspector = inspect(conn)
    existing_indexes = {idx["name"] for idx in inspector.get_indexes("coding_runs")}

    if "idx_coding_runs_thread" not in existing_indexes:
        op.create_index(
            "idx_coding_runs_thread", "coding_runs",
            ["slack_channel_id", "slack_thread_ts"],
        )

    if "idx_coding_runs_state" not in existing_indexes:
        op.create_index(
            "idx_coding_runs_state", "coding_runs",
            ["conversation_state"],
        )


def downgrade():
    for col in [
        "session_id", "conversation_state", "slack_channel_id",
        "slack_thread_ts", "worktree_path", "iteration_count",
        "last_activity_at", "project", "repo",
    ]:
        try:
            op.drop_column("coding_runs", col)
        except Exception:
            pass

    try:
        op.drop_index("idx_coding_runs_thread")
    except Exception:
        pass
    try:
        op.drop_index("idx_coding_runs_state")
    except Exception:
        pass
