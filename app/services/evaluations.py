from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.evaluation import (
    CriterionScore,
    Evaluation,
    ScoreAuditField,
    ScoreAuditLog,
)
from app.models.session import (
    EvaluationSession,
    RubricCriterion,
    SessionStatus,
    Slot,
    SlotStatus,
)
from app.models.user import User
from app.services.access import (
    get_owned_session,
    get_session,
    require_instructor,
    resolve_staff_slot_context,
    session_not_active,
    slot_not_booked,
    slot_not_found,
)
from app.services.queue_errors import slot_not_in_progress
from app.services.scoring import (
    HUNDRED,
    ZERO,
    WeightedCriterionScore,
    compute_final_score,
    compute_weighted_raw_score,
    round_score,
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


def evaluation_not_finalized() -> AppError:
    return AppError(
        409,
        "evaluation_not_finalized",
        "Only a finalized Evaluation can be corrected through this endpoint.",
    )


def incomplete_evaluation(missing_criterion_ids: list[int]) -> AppError:
    return AppError(
        409,
        "incomplete_evaluation",
        "Every Rubric Criterion must be scored before completing the Slot.",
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
        validated[criterion_id] = round_score(value)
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
        combined[criterion_id] = round_score(value)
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
            WeightedCriterionScore(
                awarded_score=combined[criterion.id],
                max_score=criterion.max_score,
                weight_percent=criterion.weight_percent,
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


def _audit_number(value: Decimal | None) -> float | None:
    return float(value) if value is not None else None


def _resolve_owner_slot(
    db: Session,
    *,
    session_id: int,
    slot_id: int,
    actor: User,
) -> tuple[EvaluationSession, Slot]:
    require_instructor(
        actor, message="You do not have permission to perform this action."
    )
    session = get_owned_session(db, session_id, actor)
    slot = db.scalar(
        select(Slot).where(
            Slot.id == slot_id,
            Slot.session_id == session.id,
        )
    )
    if slot is None:
        raise slot_not_found()
    return session, slot


def correct_finalized_evaluation(
    db: Session,
    *,
    session_id: int,
    slot_id: int,
    actor: User,
    now: datetime,
    reason: str,
    criterion_scores: list[ScoreInput] | None,
    feedback_notes: str | None,
    feedback_provided: bool,
    penalty_percent: Decimal | None,
    penalty_provided: bool,
) -> EvaluationDetail:
    session, slot = _resolve_owner_slot(
        db, session_id=session_id, slot_id=slot_id, actor=actor
    )
    if session.status != SessionStatus.ACTIVE.value:
        raise session_not_active()
    evaluation = db.scalar(
        select(Evaluation)
        .where(Evaluation.slot_id == slot.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if evaluation is None:
        raise evaluation_not_found()
    if evaluation.finalized_at is None:
        raise evaluation_not_finalized()

    criteria = _load_criteria(db, session.id)
    criteria_by_id = {criterion.id: criterion for criterion in criteria}
    existing_scores = {
        score.criterion_id: score
        for score in db.scalars(
            select(CriterionScore).where(
                CriterionScore.evaluation_id == evaluation.id
            )
        ).all()
    }
    old_scores: dict[int, Decimal] = {}
    for criterion_id, score in existing_scores.items():
        criterion = criteria_by_id.get(criterion_id)
        if criterion is None:
            continue
        value = score.awarded_score
        if value < ZERO or value > criterion.max_score:
            raise criterion_score_out_of_range(
                criterion_id, value, criterion.max_score
            )
        old_scores[criterion_id] = round_score(value)

    incoming = _validate_score_entries(
        criteria_by_id, criterion_scores or []
    )
    merged = dict(old_scores)
    merged.update(incoming)
    if criterion_scores is not None:
        missing = [
            criterion.id
            for criterion in criteria
            if criterion.id not in merged
        ]
        if missing:
            raise incomplete_evaluation(missing)

    new_penalty: Decimal | None = None
    if penalty_provided:
        assert penalty_percent is not None
        if not penalty_percent.is_finite():
            raise AppError(
                422,
                "invalid_penalty_percent",
                "penalty_percent must be a finite number between 0 and 100.",
            )
        if penalty_percent < ZERO or penalty_percent > HUNDRED:
            raise AppError(
                422,
                "invalid_penalty_percent",
                "penalty_percent must be between 0 and 100.",
            )
        new_penalty = round_score(penalty_percent)

    old_raw = evaluation.raw_weighted_score
    old_penalty = evaluation.penalty_percent
    old_final = evaluation.final_score
    old_feedback = evaluation.feedback_notes

    criterion_audits: list[tuple[int, Decimal | None, Decimal]] = []
    for criterion in criteria:
        if criterion.id not in incoming:
            continue
        previous = old_scores.get(criterion.id)
        updated = incoming[criterion.id]
        if previous == updated:
            continue
        criterion_audits.append((criterion.id, previous, updated))
        merged[criterion.id] = updated

    score_changed = bool(criterion_audits)
    feedback_changed = (
        feedback_provided and feedback_notes != old_feedback
    )
    penalty_changed = (
        penalty_provided
        and new_penalty is not None
        and new_penalty != old_penalty
    )

    new_raw = old_raw
    if score_changed:
        new_raw = compute_weighted_raw_score(
            [
                WeightedCriterionScore(
                    awarded_score=merged[criterion.id],
                    max_score=criterion.max_score,
                    weight_percent=criterion.weight_percent,
                )
                for criterion in criteria
            ]
        )
    raw_changed = score_changed and new_raw != old_raw

    new_final = old_final
    if score_changed or penalty_changed:
        effective_raw = (
            new_raw if new_raw is not None else old_raw
        )
        if effective_raw is None:
            effective_raw = compute_weighted_raw_score(
                [
                    WeightedCriterionScore(
                        awarded_score=old_scores[criterion.id],
                        max_score=criterion.max_score,
                        weight_percent=criterion.weight_percent,
                    )
                    for criterion in criteria
                ]
            )
        effective_penalty = (
            new_penalty if new_penalty is not None else old_penalty
        )
        new_final = compute_final_score(
            effective_raw, effective_penalty
        )
    final_changed = new_final != old_final

    if not (
        score_changed
        or feedback_changed
        or penalty_changed
        or raw_changed
        or final_changed
    ):
        return _load_detail(db, evaluation, session, slot)

    for criterion_id, _, updated in criterion_audits:
        score_row = existing_scores.get(criterion_id)
        if score_row is not None:
            score_row.awarded_score = updated
            score_row.updated_at = now
        else:
            db.add(
                CriterionScore(
                    evaluation_id=evaluation.id,
                    criterion_id=criterion_id,
                    awarded_score=updated,
                    created_at=now,
                    updated_at=now,
                )
            )
    if raw_changed:
        evaluation.raw_weighted_score = new_raw
    if feedback_changed:
        evaluation.feedback_notes = feedback_notes
    if penalty_changed:
        assert new_penalty is not None
        evaluation.penalty_percent = new_penalty
        evaluation.penalty_applied = new_penalty > ZERO
        evaluation.penalty_overridden = True
    if final_changed:
        evaluation.final_score = new_final
    evaluation.updated_at = now

    audit_entries: list[dict[str, object]] = []
    for criterion_id, previous, updated in criterion_audits:
        audit_entries.append(
            {
                "field": ScoreAuditField.CRITERION_SCORE.value,
                "criterion_id": criterion_id,
                "previous_value": _audit_number(previous),
                "new_value": _audit_number(updated),
            }
        )
    if feedback_changed:
        audit_entries.append(
            {
                "field": ScoreAuditField.FEEDBACK_NOTES.value,
                "criterion_id": None,
                "previous_value": old_feedback,
                "new_value": feedback_notes,
            }
        )
    if penalty_changed:
        audit_entries.append(
            {
                "field": ScoreAuditField.PENALTY_PERCENT.value,
                "criterion_id": None,
                "previous_value": _audit_number(old_penalty),
                "new_value": _audit_number(new_penalty),
            }
        )
    if raw_changed:
        audit_entries.append(
            {
                "field": ScoreAuditField.RAW_WEIGHTED_SCORE.value,
                "criterion_id": None,
                "previous_value": _audit_number(old_raw),
                "new_value": _audit_number(new_raw),
            }
        )
    if final_changed:
        audit_entries.append(
            {
                "field": ScoreAuditField.FINAL_SCORE.value,
                "criterion_id": None,
                "previous_value": _audit_number(old_final),
                "new_value": _audit_number(new_final),
            }
        )
    for entry in audit_entries:
        db.add(
            ScoreAuditLog(
                evaluation_id=evaluation.id,
                changed_by_id=actor.id,
                field=str(entry["field"]),
                criterion_id=entry["criterion_id"],
                previous_value=entry["previous_value"],
                new_value=entry["new_value"],
                reason=reason,
                changed_at=now,
            )
        )
    db.commit()
    db.refresh(evaluation)
    return _load_detail(db, evaluation, session, slot)


def list_score_audit_logs(
    db: Session,
    *,
    session_id: int,
    slot_id: int,
    user: User,
    limit: int = 100,
    offset: int = 0,
) -> list[ScoreAuditLog]:
    session, _, slot = resolve_staff_slot_context(
        db, session_id=session_id, slot_id=slot_id, user=user
    )
    evaluation = db.scalar(
        select(Evaluation).where(Evaluation.slot_id == slot.id)
    )
    if evaluation is None:
        raise evaluation_not_found()
    return list(
        db.scalars(
            select(ScoreAuditLog)
            .where(ScoreAuditLog.evaluation_id == evaluation.id)
            .order_by(ScoreAuditLog.changed_at, ScoreAuditLog.id)
            .offset(offset)
            .limit(limit)
        ).all()
    )


def get_student_evaluation(
    db: Session,
    *,
    session_id: int,
    student: User,
) -> EvaluationDetail:
    session = get_session(db, session_id)
    slot = db.scalar(
        select(Slot).where(
            Slot.session_id == session.id,
            Slot.student_id == student.id,
        )
    )
    if slot is None:
        raise slot_not_booked()
    evaluation = db.scalar(
        select(Evaluation).where(Evaluation.slot_id == slot.id)
    )
    if (
        evaluation is None
        or evaluation.finalized_at is None
    ):
        raise evaluation_not_found()
    return _load_detail(db, evaluation, session, slot)
