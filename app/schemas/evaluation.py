from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.session import StrictRequest


def _validate_numeric_awarded_score(value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(
        value, (int, float, Decimal)
    ):
        raise ValueError("awarded_score must be a finite number.")
    try:
        numeric = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("awarded_score must be a finite number.") from exc
    if not numeric.is_finite():
        raise ValueError("awarded_score must be a finite number.")
    return numeric


class CriterionScoreInput(StrictRequest):
    criterion_id: int = Field(gt=0)
    awarded_score: Decimal

    @field_validator("awarded_score", mode="before")
    @classmethod
    def _check_numeric(cls, value: object) -> Decimal:
        return _validate_numeric_awarded_score(value)


class EvaluationDraftUpdate(StrictRequest):
    criterion_scores: list[CriterionScoreInput] | None = None
    feedback_notes: str | None = None

    @model_validator(mode="after")
    def _check_fields(self) -> EvaluationDraftUpdate:
        if (
            "criterion_scores" in self.model_fields_set
            and self.criterion_scores is None
        ):
            raise ValueError("criterion_scores cannot be null.")
        if not self.model_fields_set:
            raise ValueError(
                "At least one of criterion_scores or feedback_notes must be "
                "provided."
            )
        return self


class CompleteVivaRequest(StrictRequest):
    criterion_scores: list[CriterionScoreInput] | None = None
    feedback_notes: str | None = None

    @model_validator(mode="after")
    def _check_fields(self) -> CompleteVivaRequest:
        if (
            "criterion_scores" in self.model_fields_set
            and self.criterion_scores is None
        ):
            raise ValueError("criterion_scores cannot be null.")
        return self


class CriterionScoreRead(BaseModel):
    criterion_id: int
    title: str
    max_score: float
    weight_percent: float
    display_order: int
    awarded_score: float


class StaffEvaluationRead(BaseModel):
    id: int
    session_id: int
    slot_id: int
    evaluator_id: int
    finalized: bool
    raw_weighted_score: float | None
    penalty_percent: float
    penalty_applied: bool
    final_score: float | None
    feedback_notes: str | None
    finalized_at: datetime | None
    criterion_scores: list[CriterionScoreRead]
    created_at: datetime
    updated_at: datetime


class StudentEvaluationRead(BaseModel):
    """Staff-only fields such as ``feedback_notes`` are intentionally absent."""

    id: int
    session_id: int
    slot_id: int
    raw_weighted_score: float | None
    penalty_percent: float
    penalty_applied: bool
    final_score: float | None
    finalized_at: datetime
    criterion_scores: list[CriterionScoreRead]
