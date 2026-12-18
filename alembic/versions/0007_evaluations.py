"""evaluations and criterion scores tables

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-18

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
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
        "evaluations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("slot_id", sa.Integer(), nullable=False),
        sa.Column("evaluator_id", sa.Integer(), nullable=False),
        sa.Column("raw_weighted_score", sa.Numeric(8, 2), nullable=True),
        sa.Column(
            "penalty_percent",
            sa.Numeric(5, 2),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "penalty_applied",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("final_score", sa.Numeric(8, 2), nullable=True),
        sa.Column("feedback_notes", sa.Text(), nullable=True),
        sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "penalty_percent >= 0 AND penalty_percent <= 100",
            name="ck_evaluations_penalty_percent",
        ),
        sa.CheckConstraint(
            "raw_weighted_score IS NULL OR "
            "(raw_weighted_score >= 0 AND raw_weighted_score <= 100)",
            name="ck_evaluations_raw_weighted_score",
        ),
        sa.CheckConstraint(
            "final_score IS NULL OR (final_score >= 0 AND final_score <= 100)",
            name="ck_evaluations_final_score",
        ),
        sa.ForeignKeyConstraint(
            ["slot_id"],
            ["slots.id"],
            name="fk_evaluations_slot_id_slots",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["evaluator_id"],
            ["users.id"],
            name="fk_evaluations_evaluator_id_users",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("slot_id", name="uq_evaluations_slot_id"),
    )
    op.create_index(
        "ix_evaluations_evaluator_id", "evaluations", ["evaluator_id"]
    )
    op.create_index(
        "ix_evaluations_finalized_at", "evaluations", ["finalized_at"]
    )

    op.create_table(
        "criterion_scores",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("evaluation_id", sa.Integer(), nullable=False),
        sa.Column("criterion_id", sa.Integer(), nullable=False),
        sa.Column("awarded_score", sa.Numeric(8, 2), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            "awarded_score >= 0", name="ck_criterion_scores_awarded_score"
        ),
        sa.ForeignKeyConstraint(
            ["evaluation_id"],
            ["evaluations.id"],
            name="fk_criterion_scores_evaluation_id_evaluations",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["criterion_id"],
            ["rubric_criteria.id"],
            name="fk_criterion_scores_criterion_id_rubric_criteria",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "evaluation_id",
            "criterion_id",
            name="uq_criterion_scores_evaluation_criterion",
        ),
    )
    op.create_index(
        "ix_criterion_scores_criterion_id",
        "criterion_scores",
        ["criterion_id"],
    )


def downgrade() -> None:
    op.drop_table("criterion_scores")
    op.drop_table("evaluations")
