from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.mixins import TimestampMixin


class Evaluation(TimestampMixin, Base):
    """The single assessment record for a Slot (1:1).

    Draft scoring stores criterion scores and feedback before ``finalized_at``
    is set. Completing the viva finalizes the row with the weighted totals and
    late-penalty fields. Penalty fields stay neutral (0% / not applied) until
    the Late Penalty / Submission Import workflow computes them.
    """

    __tablename__ = "evaluations"
    __table_args__ = (
        UniqueConstraint("slot_id", name="uq_evaluations_slot_id"),
        CheckConstraint(
            "penalty_percent >= 0 AND penalty_percent <= 100",
            name="ck_evaluations_penalty_percent",
        ),
        CheckConstraint(
            "raw_weighted_score IS NULL OR "
            "(raw_weighted_score >= 0 AND raw_weighted_score <= 100)",
            name="ck_evaluations_raw_weighted_score",
        ),
        CheckConstraint(
            "final_score IS NULL OR (final_score >= 0 AND final_score <= 100)",
            name="ck_evaluations_final_score",
        ),
        Index("ix_evaluations_evaluator_id", "evaluator_id"),
        Index("ix_evaluations_finalized_at", "finalized_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slot_id: Mapped[int] = mapped_column(
        ForeignKey("slots.id", ondelete="CASCADE"),
        nullable=False,
    )
    evaluator_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    raw_weighted_score: Mapped[Decimal | None] = mapped_column(
        Numeric(8, 2), nullable=True
    )
    penalty_percent: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        nullable=False,
        default=Decimal("0"),
        server_default=text("0"),
    )
    penalty_applied: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    final_score: Mapped[Decimal | None] = mapped_column(
        Numeric(8, 2), nullable=True
    )
    feedback_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    finalized_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    criterion_scores: Mapped[list[CriterionScore]] = relationship(
        back_populates="evaluation",
        cascade="all, delete-orphan",
    )


class CriterionScore(TimestampMixin, Base):
    """One Rubric Criterion's awarded score within an Evaluation."""

    __tablename__ = "criterion_scores"
    __table_args__ = (
        UniqueConstraint(
            "evaluation_id",
            "criterion_id",
            name="uq_criterion_scores_evaluation_criterion",
        ),
        CheckConstraint(
            "awarded_score >= 0", name="ck_criterion_scores_awarded_score"
        ),
        Index("ix_criterion_scores_criterion_id", "criterion_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    evaluation_id: Mapped[int] = mapped_column(
        ForeignKey("evaluations.id", ondelete="CASCADE"),
        nullable=False,
    )
    criterion_id: Mapped[int] = mapped_column(
        ForeignKey("rubric_criteria.id", ondelete="CASCADE"),
        nullable=False,
    )
    awarded_score: Mapped[Decimal] = mapped_column(
        Numeric(8, 2), nullable=False
    )

    evaluation: Mapped[Evaluation] = relationship(
        back_populates="criterion_scores"
    )
