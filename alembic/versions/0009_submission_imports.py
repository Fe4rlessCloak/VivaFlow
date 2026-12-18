"""submission imports and row report tables

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-18

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

SUBMISSION_IMPORT_OUTCOME_VALUES = (
    "applied",
    "unknown_reg_no",
    "not_booked",
    "invalid",
    "flagged_finalized",
)

revision: str = "0009"
down_revision: str | None = "0008"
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
        "submission_imports",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.Integer(), nullable=False),
        sa.Column("uploaded_by_id", sa.Integer(), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["evaluation_sessions.id"],
            name="fk_submission_imports_session_id_evaluation_sessions",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by_id"],
            ["users.id"],
            name="fk_submission_imports_uploaded_by_id_users",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_submission_imports_uploaded_by_id",
        "submission_imports",
        ["uploaded_by_id"],
    )
    op.create_index(
        "ix_submission_imports_session_id_created_at",
        "submission_imports",
        ["session_id", "created_at"],
    )

    op.create_table(
        "submission_import_rows",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("submission_import_id", sa.Integer(), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("reg_no", sa.String(length=128), nullable=False),
        sa.Column("submitted_at_raw", sa.Text(), nullable=True),
        sa.Column(
            "parsed_submitted_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("student_id", sa.Integer(), nullable=True),
        sa.Column("slot_id", sa.Integer(), nullable=True),
        sa.Column("lane_id", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "outcome IN ("
            + ", ".join(
                f"'{value}'"
                for value in SUBMISSION_IMPORT_OUTCOME_VALUES
            )
            + ")",
            name="ck_submission_import_rows_outcome",
        ),
        sa.ForeignKeyConstraint(
            ["submission_import_id"],
            ["submission_imports.id"],
            name="fk_submission_import_rows_import_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["student_id"],
            ["users.id"],
            name="fk_submission_import_rows_student_id_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["slot_id"],
            ["slots.id"],
            name="fk_submission_import_rows_slot_id_slots",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["lane_id"],
            ["lanes.id"],
            name="fk_submission_import_rows_lane_id_lanes",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "submission_import_id",
            "row_number",
            name="uq_submission_import_rows_import_row_number",
        ),
    )
    op.create_index(
        "ix_submission_import_rows_import_id",
        "submission_import_rows",
        ["submission_import_id"],
    )
    op.create_index(
        "ix_submission_import_rows_student_id",
        "submission_import_rows",
        ["student_id"],
    )
    op.create_index(
        "ix_submission_import_rows_slot_id",
        "submission_import_rows",
        ["slot_id"],
    )


def downgrade() -> None:
    op.drop_table("submission_import_rows")
    op.drop_table("submission_imports")
