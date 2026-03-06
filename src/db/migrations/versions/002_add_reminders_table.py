"""Add reminders table.

Revision ID: 002
Create Date: 2026-03-06
"""

from alembic import op
from sqlalchemy import inspect
import sqlalchemy as sa

revision = "002"
down_revision = "001"
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    inspector = inspect(conn)
    if "reminders" not in inspector.get_table_names():
        op.create_table(
            "reminders",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("user_id", sa.String(50), nullable=False),
            sa.Column("channel_id", sa.String(50), nullable=True),
            sa.Column("thread_ts", sa.String(50), nullable=True),
            sa.Column("reminder_text", sa.Text(), nullable=False),
            sa.Column("source_url", sa.String(500), nullable=True),
            sa.Column("remind_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("is_delivered", sa.Boolean(), default=False),
        )
        op.create_index("idx_reminders_user_id", "reminders", ["user_id"])
        op.create_index("idx_reminders_remind_at", "reminders", ["remind_at"])


def downgrade():
    op.drop_table("reminders")
