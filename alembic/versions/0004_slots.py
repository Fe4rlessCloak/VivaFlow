"""slots table

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-18

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "slots",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.Integer(), nullable=False),
        sa.Column("lane_id", sa.Integer(), nullable=False),
        sa.Column("student_id", sa.Integer(), nullable=True),
        sa.Column("slot_number", sa.Integer(), nullable=False),
        sa.Column("queue_position", sa.Integer(), nullable=False),
        sa.Column("scheduled_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("estimated_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("check_in_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("submission_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("actual_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("actual_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default="open",
            nullable=False,
        ),
        sa.Column(
            "requeue_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        *_timestamps(),
        sa.CheckConstraint(
            "status IN ('open', 'waiting', 'checked_in', 'in_progress', "
            "'completed', 'no_show')",
            name="ck_slots_status",
        ),
        sa.CheckConstraint(
            "slot_number >= 1", name="ck_slots_slot_number"
        ),
        sa.CheckConstraint(
            "queue_position >= 1", name="ck_slots_queue_position"
        ),
        sa.CheckConstraint(
            "requeue_count >= 0", name="ck_slots_requeue_count"
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["evaluation_sessions.id"],
            name="fk_slots_session_id_evaluation_sessions",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["lane_id"],
            ["lanes.id"],
            name="fk_slots_lane_id_lanes",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["student_id"],
            ["users.id"],
            name="fk_slots_student_id_users",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "lane_id", "slot_number", name="uq_slots_lane_slot_number"
        ),
    )
    op.create_index(
        "ix_slots_session_id_lane_id_status",
        "slots",
        ["session_id", "lane_id", "status"],
    )
    op.create_index(
        "ix_slots_lane_id_queue_position",
        "slots",
        ["lane_id", "queue_position"],
    )
    op.create_index("ix_slots_student_id", "slots", ["student_id"])
    op.create_index(
        "uq_slots_session_student",
        "slots",
        ["session_id", "student_id"],
        unique=True,
        postgresql_where=sa.text("student_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_table("slots")
