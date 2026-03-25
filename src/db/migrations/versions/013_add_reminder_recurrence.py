"""Add recurrence and target columns to reminders table for recurring and channel reminders.

Revision ID: 013
Create Date: 2026-03-25
"""

from alembic import op
import sqlalchemy as sa

revision = "013"
down_revision = "012"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("reminders") as batch_op:
        batch_op.add_column(sa.Column("recurrence", sa.String(100), nullable=True))
        batch_op.add_column(
            sa.Column("target", sa.String(10), nullable=False, server_default="dm")
        )


def downgrade():
    with op.batch_alter_table("reminders") as batch_op:
        batch_op.drop_column("target")
        batch_op.drop_column("recurrence")
