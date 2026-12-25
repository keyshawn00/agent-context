"""Add idempotency metadata to events.

Revision ID: 0003_event_idempotency
Revises: 0002_run_heartbeat
"""
from alembic import op
import sqlalchemy as sa

revision = "0003_event_idempotency"
down_revision = "0002_run_heartbeat"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("events") as batch_op:
        batch_op.add_column(sa.Column("idempotency_key", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("payload_hash", sa.String(length=64), nullable=True))
        batch_op.create_unique_constraint(
            "uq_events_run_idempotency", ["run_id", "idempotency_key"]
        )


def downgrade() -> None:
    with op.batch_alter_table("events") as batch_op:
        batch_op.drop_constraint("uq_events_run_idempotency", type_="unique")
        batch_op.drop_column("payload_hash")
        batch_op.drop_column("idempotency_key")
