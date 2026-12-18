"""score audit logs and penalty override marker

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-18

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.models.evaluation import SCORE_AUDIT_FIELD_VALUES

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "evaluations",
        sa.Column(
            "penalty_overridden",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )

    op.create_table(
        "score_audit_logs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("evaluation_id", sa.Integer(), nullable=False),
        sa.Column("changed_by_id", sa.Integer(), nullable=False),
        sa.Column("field", sa.String(length=32), nullable=False),
        sa.Column("criterion_id", sa.Integer(), nullable=True),
        sa.Column(
            "previous_value",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column(
            "new_value",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "changed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "field IN ("
            + ", ".join(
                f"'{value}'" for value in SCORE_AUDIT_FIELD_VALUES
            )
            + ")",
            name="ck_score_audit_logs_field",
        ),
        sa.ForeignKeyConstraint(
            ["evaluation_id"],
            ["evaluations.id"],
            name="fk_score_audit_logs_evaluation_id_evaluations",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["changed_by_id"],
            ["users.id"],
            name="fk_score_audit_logs_changed_by_id_users",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["criterion_id"],
            ["rubric_criteria.id"],
            name="fk_score_audit_logs_criterion_id_rubric_criteria",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_score_audit_logs_evaluation_id_changed_at",
        "score_audit_logs",
        ["evaluation_id", "changed_at"],
    )
    op.create_index(
        "ix_score_audit_logs_changed_by_id",
        "score_audit_logs",
        ["changed_by_id"],
    )


def downgrade() -> None:
    op.drop_table("score_audit_logs")
    op.drop_column("evaluations", "penalty_overridden")
