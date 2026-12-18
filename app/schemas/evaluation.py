from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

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


def _validate_numeric_penalty_percent(value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(
        value, (int, float, Decimal)
    ):
        raise ValueError("penalty_percent must be a finite number.")
    try:
        numeric = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("penalty_percent must be a finite number.") from exc
    if not numeric.is_finite():
        raise ValueError("penalty_percent must be a finite number.")
    if numeric < 0 or numeric > 100:
        raise ValueError("penalty_percent must be between 0 and 100.")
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


class EvaluationCorrectionRequest(StrictRequest):
    """Owning-instructor correction to a finalized Evaluation.

    Criterion scores are partial updates merged over the evaluation's
    existing criterion scores; the merged set must cover every Rubric
    Criterion. ``feedback_notes`` may be null to clear it.
    """

    criterion_scores: list[CriterionScoreInput] | None = Field(
        default=None, min_length=1
    )
    feedback_notes: str | None = None
    penalty_percent: Decimal | None = None
    reason: str

    @field_validator("penalty_percent", mode="before")
    @classmethod
    def _check_numeric_penalty(cls, value: object) -> object:
        if value is None:
            return None
        return _validate_numeric_penalty_percent(value)

    @field_validator("reason", mode="before")
    @classmethod
    def _strip_reason(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("reason", mode="after")
    @classmethod
    def _require_reason(cls, value: str) -> str:
        if not value:
            raise ValueError("reason must be a non-empty string.")
        return value

    @model_validator(mode="after")
    def _check_fields(self) -> EvaluationCorrectionRequest:
        if (
            "criterion_scores" in self.model_fields_set
            and self.criterion_scores is None
        ):
            raise ValueError("criterion_scores cannot be null.")
        if (
            "penalty_percent" in self.model_fields_set
            and self.penalty_percent is None
        ):
            raise ValueError("penalty_percent cannot be null.")
        if not (
            {"criterion_scores", "feedback_notes", "penalty_percent"}
            & self.model_fields_set
        ):
            raise ValueError(
                "At least one of criterion_scores, feedback_notes, or "
                "penalty_percent must be provided."
            )
        return self


class CompleteEvaluationRequest(StrictRequest):
    criterion_scores: list[CriterionScoreInput] | None = None
    feedback_notes: str | None = None

    @model_validator(mode="after")
    def _check_fields(self) -> CompleteEvaluationRequest:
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
    penalty_overridden: bool
    final_score: float | None
    feedback_notes: str | None
    finalized_at: datetime | None
    criterion_scores: list[CriterionScoreRead]
    created_at: datetime
    updated_at: datetime


class ScoreAuditLogRead(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    evaluation_id: int
    changed_by_id: int
    field: str
    criterion_id: int | None
    previous_value: Any = None
    new_value: Any = None
    reason: str
    changed_at: datetime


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
