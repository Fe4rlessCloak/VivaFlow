from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.evaluation import CriterionScore, Evaluation
from app.models.session import (
    EvaluationSession,
    RubricCriterion,
    SessionStatus,
    Slot,
    SlotStatus,
)
from app.models.user import User
from app.services.live_queue import (
    booking_not_found,
    resolve_staff_slot_context,
    session_not_active,
    session_not_found,
    slot_not_found,
    slot_not_in_progress,
)
from app.services.scoring import (
    ZERO,
    compute_final_score,
    compute_weighted_raw_score,
    quantize_awarded_score,
    select_late_penalty_percent,
)


@dataclass(frozen=True)
class ScoreInput:
    criterion_id: int
    awarded_score: Decimal


@dataclass(frozen=True)
class EvaluationCriterionRow:
    criterion: RubricCriterion
    awarded_score: Decimal


@dataclass
class EvaluationDetail:
    evaluation: Evaluation
    session: EvaluationSession
    slot: Slot
    scores: list[EvaluationCriterionRow]


def evaluation_not_found() -> AppError:
    return AppError(404, "evaluation_not_found", "Evaluation not found.")


def evaluation_already_finalized() -> AppError:
    return AppError(
        409,
        "evaluation_already_finalized",
        "Evaluation is already finalized and cannot be edited as a draft.",
    )


def incomplete_evaluation(missing_criterion_ids: list[int]) -> AppError:
    return AppError(
        409,
        "incomplete_evaluation",
        "Every Rubric Criterion must be scored before completing the viva.",
        details={"missing_criterion_ids": missing_criterion_ids},
    )


def unknown_rubric_criterion(criterion_id: int) -> AppError:
    return AppError(
        422,
        "unknown_rubric_criterion",
        "Criterion score references a Rubric Criterion that does not belong "
        "to this Evaluation Session.",
        details={"criterion_id": criterion_id},
    )


def duplicate_criterion_score(criterion_id: int) -> AppError:
    return AppError(
        422,
        "duplicate_criterion_score",
        "Each Rubric Criterion may be scored at most once.",
        details={"criterion_id": criterion_id},
    )


def criterion_score_out_of_range(
    criterion_id: int, awarded_score: Decimal, max_score: Decimal
) -> AppError:
    return AppError(
        422,
        "criterion_score_out_of_range",
        "Awarded score must be a finite number between 0 and the Rubric "
        "Criterion's max_score.",
        details={
            "criterion_id": criterion_id,
            "awarded_score": float(awarded_score),
            "max_score": float(max_score),
        },
    )


def invalid_criterion_score(criterion_id: int) -> AppError:
    return AppError(
        422,
        "invalid_criterion_score",
        "Awarded score must be a finite number.",
        details={"criterion_id": criterion_id},
    )


def _load_criteria(
    db: Session, session_id: int
) -> list[RubricCriterion]:
    return list(
        db.scalars(
            select(RubricCriterion)
            .where(RubricCriterion.session_id == session_id)
            .order_by(RubricCriterion.display_order, RubricCriterion.id)
        ).all()
    )


def _validate_score_entries(
    criteria_by_id: dict[int, RubricCriterion],
    entries: list[ScoreInput],
) -> dict[int, Decimal]:
    seen: set[int] = set()
    validated: dict[int, Decimal] = {}
    for entry in entries:
        criterion_id = entry.criterion_id
        if criterion_id in seen:
            raise duplicate_criterion_score(criterion_id)
        seen.add(criterion_id)
        criterion = criteria_by_id.get(criterion_id)
        if criterion is None:
            raise unknown_rubric_criterion(criterion_id)

        value = entry.awarded_score
        if not isinstance(value, Decimal):
            if isinstance(value, bool):
                raise invalid_criterion_score(criterion_id)
            try:
                value = Decimal(str(value))
            except (InvalidOperation, ValueError) as exc:
                raise invalid_criterion_score(criterion_id) from exc
        if not value.is_finite():
            raise invalid_criterion_score(criterion_id)
        if value < ZERO or value > criterion.max_score:
            raise criterion_score_out_of_range(
                criterion_id, value, criterion.max_score
            )
        validated[criterion_id] = quantize_awarded_score(value)
    return validated


def _load_detail(
    db: Session,
    evaluation: Evaluation,
    session: EvaluationSession,
    slot: Slot,
) -> EvaluationDetail:
    rows = db.execute(
        select(CriterionScore, RubricCriterion)
        .join(
            RubricCriterion,
            CriterionScore.criterion_id == RubricCriterion.id,
        )
        .where(CriterionScore.evaluation_id == evaluation.id)
        .order_by(RubricCriterion.display_order, RubricCriterion.id)
    ).all()
    scores = [
        EvaluationCriterionRow(
            criterion=criterion,
            awarded_score=score.awarded_score,
        )
        for score, criterion in rows
    ]
    return EvaluationDetail(
        evaluation=evaluation,
        session=session,
        slot=slot,
        scores=scores,
    )


def _lock_slot(db: Session, slot_id: int) -> Slot | None:
    return db.scalar(
        select(Slot)
        .where(Slot.id == slot_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def save_draft(
    db: Session,
    *,
    session_id: int,
    slot_id: int,
    actor: User,
    now: datetime,
    criterion_scores: list[ScoreInput] | None,
    feedback_notes: str | None,
    feedback_provided: bool,
) -> EvaluationDetail:
    session, _, slot = resolve_staff_slot_context(
        db, session_id=session_id, slot_id=slot_id, user=actor
    )
    if session.status != SessionStatus.ACTIVE.value:
        raise session_not_active()

    target = _lock_slot(db, slot.id)
    if target is None:
        raise slot_not_found()
    evaluation = db.scalar(
        select(Evaluation)
        .where(Evaluation.slot_id == target.id)
        .with_for_update()
    )
    if evaluation is not None and evaluation.finalized_at is not None:
        raise evaluation_already_finalized()
    if target.status != SlotStatus.IN_PROGRESS.value:
        raise slot_not_in_progress()

    criteria = _load_criteria(db, session.id)
    criteria_by_id = {criterion.id: criterion for criterion in criteria}
    validated = _validate_score_entries(criteria_by_id, criterion_scores or [])

    if evaluation is None:
        evaluation = Evaluation(
            slot_id=target.id,
            evaluator_id=actor.id,
            raw_weighted_score=None,
            penalty_percent=ZERO,
            penalty_applied=False,
            final_score=None,
            feedback_notes=feedback_notes if feedback_provided else None,
            finalized_at=None,
            created_at=now,
            updated_at=now,
        )
        db.add(evaluation)
        db.flush()
    else:
        if feedback_provided:
            evaluation.feedback_notes = feedback_notes
        evaluation.updated_at = now

    existing_scores = {
        score.criterion_id: score
        for score in db.scalars(
            select(CriterionScore).where(
                CriterionScore.evaluation_id == evaluation.id
            )
        ).all()
    }
    for criterion_id, awarded_score in validated.items():
        existing = existing_scores.get(criterion_id)
        if existing is not None:
            existing.awarded_score = awarded_score
            existing.updated_at = now
        else:
            db.add(
                CriterionScore(
                    evaluation_id=evaluation.id,
                    criterion_id=criterion_id,
                    awarded_score=awarded_score,
                    created_at=now,
                    updated_at=now,
                )
            )
    db.commit()
    db.refresh(evaluation)
    return _load_detail(db, evaluation, session, target)


def finalize_evaluation_for_completion(
    db: Session,
    *,
    session: EvaluationSession,
    slot: Slot,
    actor: User,
    now: datetime,
    criterion_scores: list[ScoreInput] | None,
    feedback_notes: str | None,
    feedback_provided: bool,
) -> Evaluation:
    criteria = _load_criteria(db, session.id)
    criteria_by_id = {criterion.id: criterion for criterion in criteria}

    evaluation = db.scalar(
        select(Evaluation)
        .where(Evaluation.slot_id == slot.id)
        .with_for_update()
    )
    if evaluation is not None and evaluation.finalized_at is not None:
        raise evaluation_already_finalized()

    existing_scores: dict[int, CriterionScore] = {}
    if evaluation is not None:
        existing_scores = {
            score.criterion_id: score
            for score in db.scalars(
                select(CriterionScore).where(
                    CriterionScore.evaluation_id == evaluation.id
                )
            ).all()
        }

    incoming = _validate_score_entries(
        criteria_by_id, criterion_scores or []
    )
    combined: dict[int, Decimal] = {}
    for criterion_id, score in existing_scores.items():
        criterion = criteria_by_id.get(criterion_id)
        if criterion is None:
            continue
        value = score.awarded_score
        if value < ZERO or value > criterion.max_score:
            raise criterion_score_out_of_range(
                criterion_id, value, criterion.max_score
            )
        combined[criterion_id] = quantize_awarded_score(value)
    combined.update(incoming)

    missing = [
        criterion.id
        for criterion in criteria
        if criterion.id not in combined
    ]
    if missing:
        raise incomplete_evaluation(missing)

    raw_weighted_score = compute_weighted_raw_score(
        [
            (
                combined[criterion.id],
                criterion.max_score,
                criterion.weight_percent,
            )
            for criterion in criteria
        ]
    )
    penalty_percent = select_late_penalty_percent(
        submission_time=slot.submission_time,
        submission_deadline=session.submission_deadline,
        penalty_tiers=session.penalty_tiers,
    )
    # True only when a positive tier percentage was matched; a 0% tier,
    # on-time submission, or missing timestamp leaves it false.
    penalty_applied = penalty_percent > ZERO
    final_score = compute_final_score(
        raw_weighted_score, penalty_percent
    )

    if evaluation is None:
        evaluation = Evaluation(
            slot_id=slot.id,
            evaluator_id=actor.id,
            raw_weighted_score=raw_weighted_score,
            penalty_percent=penalty_percent,
            penalty_applied=penalty_applied,
            final_score=final_score,
            feedback_notes=feedback_notes if feedback_provided else None,
            finalized_at=now,
            created_at=now,
            updated_at=now,
        )
        db.add(evaluation)
        db.flush()
    else:
        evaluation.evaluator_id = actor.id
        evaluation.raw_weighted_score = raw_weighted_score
        evaluation.penalty_percent = penalty_percent
        evaluation.penalty_applied = penalty_applied
        evaluation.final_score = final_score
        if feedback_provided:
            evaluation.feedback_notes = feedback_notes
        evaluation.finalized_at = now
        evaluation.updated_at = now

    for criterion in criteria:
        awarded_score = combined[criterion.id]
        existing = existing_scores.get(criterion.id)
        if existing is not None:
            existing.awarded_score = awarded_score
            existing.updated_at = now
        else:
            db.add(
                CriterionScore(
                    evaluation_id=evaluation.id,
                    criterion_id=criterion.id,
                    awarded_score=awarded_score,
                    created_at=now,
                    updated_at=now,
                )
            )
    return evaluation


def get_staff_evaluation(
    db: Session,
    *,
    session_id: int,
    slot_id: int,
    user: User,
) -> EvaluationDetail:
    session, _, slot = resolve_staff_slot_context(
        db, session_id=session_id, slot_id=slot_id, user=user
    )
    evaluation = db.scalar(
        select(Evaluation).where(Evaluation.slot_id == slot.id)
    )
    if evaluation is None:
        raise evaluation_not_found()
    return _load_detail(db, evaluation, session, slot)


def get_student_evaluation(
    db: Session,
    *,
    session_id: int,
    student: User,
) -> EvaluationDetail:
    session = db.get(EvaluationSession, session_id)
    if session is None:
        raise session_not_found()
    slot = db.scalar(
        select(Slot).where(
            Slot.session_id == session.id,
            Slot.student_id == student.id,
        )
    )
    if slot is None:
        raise booking_not_found()
    evaluation = db.scalar(
        select(Evaluation).where(Evaluation.slot_id == slot.id)
    )
    if (
        evaluation is None
        or evaluation.finalized_at is None
    ):
        raise evaluation_not_found()
    return _load_detail(db, evaluation, session, slot)
