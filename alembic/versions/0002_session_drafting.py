"""session drafting schema

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-18

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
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
        "evaluation_sessions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("instructor_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("course_code", sa.String(length=64), nullable=False),
        sa.Column("start_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("slot_duration_mins", sa.Integer(), nullable=False),
        sa.Column(
            "grace_minutes",
            sa.Integer(),
            server_default=sa.text("5"),
            nullable=False,
        ),
        sa.Column(
            "requeue_window",
            sa.Integer(),
            server_default=sa.text("3"),
            nullable=False,
        ),
        sa.Column("submission_deadline", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "penalty_rule_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default="draft",
            nullable=False,
        ),
        sa.Column(
            "timezone",
            sa.String(length=64),
            server_default="Asia/Karachi",
            nullable=False,
        ),
        *_timestamps(),
        sa.CheckConstraint(
            "status IN ('draft', 'open', 'active', 'completed')",
            name="ck_evaluation_sessions_status",
        ),
        sa.CheckConstraint(
            "end_time > start_time", name="ck_evaluation_sessions_window"
        ),
        sa.CheckConstraint(
            "slot_duration_mins > 0",
            name="ck_evaluation_sessions_slot_duration",
        ),
        sa.CheckConstraint(
            "grace_minutes >= 0",
            name="ck_evaluation_sessions_grace_minutes",
        ),
        sa.CheckConstraint(
            "requeue_window >= 0",
            name="ck_evaluation_sessions_requeue_window",
        ),
        sa.ForeignKeyConstraint(
            ["instructor_id"],
            ["users.id"],
            name="fk_evaluation_sessions_instructor_id_users",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_evaluation_sessions_instructor_id",
        "evaluation_sessions",
        ["instructor_id"],
    )

    op.create_table(
        "rubric_criteria",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("max_score", sa.Numeric(precision=8, scale=2), nullable=False),
        sa.Column(
            "weight_percent", sa.Numeric(precision=5, scale=2), nullable=False
        ),
        sa.Column("display_order", sa.Integer(), nullable=False),
        *_timestamps(),
        sa.CheckConstraint("max_score > 0", name="ck_rubric_criteria_max_score"),
        sa.CheckConstraint(
            "weight_percent > 0 AND weight_percent <= 100",
            name="ck_rubric_criteria_weight_percent",
        ),
        sa.CheckConstraint(
            "display_order >= 1", name="ck_rubric_criteria_display_order"
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["evaluation_sessions.id"],
            name="fk_rubric_criteria_session_id_evaluation_sessions",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_rubric_criteria_session_id", "rubric_criteria", ["session_id"]
    )

    op.create_table(
        "lanes",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.Integer(), nullable=False),
        sa.Column("ta_id", sa.Integer(), nullable=False),
        sa.Column("lane_order", sa.Integer(), nullable=False),
        *_timestamps(),
        sa.CheckConstraint("lane_order >= 1", name="ck_lanes_lane_order"),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["evaluation_sessions.id"],
            name="fk_lanes_session_id_evaluation_sessions",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["ta_id"],
            ["users.id"],
            name="fk_lanes_ta_id_users",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("session_id", "ta_id", name="uq_lanes_session_ta"),
        sa.UniqueConstraint(
            "session_id", "lane_order", name="uq_lanes_session_lane_order"
        ),
    )
    op.create_index("ix_lanes_session_id", "lanes", ["session_id"])
    op.create_index("ix_lanes_ta_id", "lanes", ["ta_id"])

    op.create_table(
        "lane_breaks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("lane_id", sa.Integer(), nullable=False),
        sa.Column(
            "break_type",
            sa.String(length=20),
            server_default="scheduled",
            nullable=False,
        ),
        sa.Column("after_slot_number", sa.Integer(), nullable=True),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "break_type IN ('scheduled', 'live')",
            name="ck_lane_breaks_break_type",
        ),
        sa.CheckConstraint(
            "after_slot_number IS NULL OR after_slot_number >= 1",
            name="ck_lane_breaks_after_slot_number",
        ),
        sa.CheckConstraint(
            "(after_slot_number IS NOT NULL "
            "AND starts_at IS NULL AND ends_at IS NULL) "
            "OR (after_slot_number IS NULL "
            "AND starts_at IS NOT NULL AND ends_at IS NOT NULL "
            "AND ends_at > starts_at)",
            name="ck_lane_breaks_shape",
        ),
        sa.ForeignKeyConstraint(
            ["lane_id"],
            ["lanes.id"],
            name="fk_lane_breaks_lane_id_lanes",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_lane_breaks_lane_id", "lane_breaks", ["lane_id"])


def downgrade() -> None:
    op.drop_table("lane_breaks")
    op.drop_table("lanes")
    op.drop_table("rubric_criteria")
    op.drop_table("evaluation_sessions")
