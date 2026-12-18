"""queue events append-only table

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-18

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.models.queue import QUEUE_EVENT_TYPE_VALUES

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "queue_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.Integer(), nullable=False),
        sa.Column("lane_id", sa.Integer(), nullable=False),
        sa.Column("slot_id", sa.Integer(), nullable=True),
        sa.Column("event_type", sa.String(length=40), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("delta_minutes", sa.Integer(), nullable=True),
        sa.Column("reason", sa.String(length=500), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "event_type IN ("
            + ", ".join(f"'{value}'" for value in QUEUE_EVENT_TYPE_VALUES)
            + ")",
            name="ck_queue_events_event_type",
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["evaluation_sessions.id"],
            name="fk_queue_events_session_id_evaluation_sessions",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["lane_id"],
            ["lanes.id"],
            name="fk_queue_events_lane_id_lanes",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["slot_id"],
            ["slots.id"],
            name="fk_queue_events_slot_id_slots",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name="fk_queue_events_actor_id_users",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_queue_events_lane_id_created_at",
        "queue_events",
        ["lane_id", "created_at"],
    )
    op.create_index(
        "ix_queue_events_slot_id_created_at",
        "queue_events",
        ["slot_id", "created_at"],
    )
    op.create_index(
        "ix_queue_events_session_id_created_at",
        "queue_events",
        ["session_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_table("queue_events")
