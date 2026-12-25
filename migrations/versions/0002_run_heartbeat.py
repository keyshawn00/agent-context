"""Add Run heartbeat for safe stale-run detection.

Revision ID: 0002_run_heartbeat
Revises: 0001_initial
"""
from alembic import op
import sqlalchemy as sa

revision = "0002_run_heartbeat"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_runs_status_heartbeat", "runs", ["status", "heartbeat_at"])


def downgrade() -> None:
    op.drop_index("ix_runs_status_heartbeat", table_name="runs")
    op.drop_column("runs", "heartbeat_at")
