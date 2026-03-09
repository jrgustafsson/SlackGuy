"""Add token_usage table for LLM cost tracking.

Revision ID: 007
Create Date: 2026-03-09
"""

from alembic import op
from sqlalchemy import inspect
import sqlalchemy as sa

revision = "007"
down_revision = "006"
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    inspector = inspect(conn)

    if "token_usage" not in inspector.get_table_names():
        op.create_table(
            "token_usage",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("operation", sa.String(50), nullable=False),
            sa.Column("model", sa.String(100), nullable=False),
            sa.Column("input_tokens", sa.Integer(), server_default="0"),
            sa.Column("output_tokens", sa.Integer(), server_default="0"),
            sa.Column("cached_tokens", sa.Integer(), server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("idx_token_usage_created_at", "token_usage", ["created_at"])
        op.create_index("idx_token_usage_operation", "token_usage", ["operation"])


def downgrade():
    op.drop_table("token_usage")
