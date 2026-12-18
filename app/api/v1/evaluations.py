from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import DbSession, Now, require_roles
from app.models.user import Role, User
from app.schemas.evaluation import (
    CompleteEvaluationRequest,
    CriterionScoreRead,
    EvaluationCorrectionRequest,
    EvaluationDraftUpdate,
    ScoreAuditLogRead,
    StaffEvaluationRead,
    StudentEvaluationRead,
)
from app.services import evaluations as evaluation_service
from app.services.evaluations import EvaluationDetail, ScoreInput

router = APIRouter(prefix="/sessions", tags=["evaluations"])

StudentUser = Annotated[User, Depends(require_roles(Role.STUDENT))]
StaffUser = Annotated[User, Depends(require_roles(Role.TA, Role.INSTRUCTOR))]
InstructorUser = Annotated[User, Depends(require_roles(Role.INSTRUCTOR))]


def score_inputs_from_payload(
    payload: (
        EvaluationDraftUpdate
        | EvaluationCorrectionRequest
        | CompleteEvaluationRequest
        | None
    ),
) -> list[ScoreInput] | None:
    if (
        payload is None
        or "criterion_scores" not in payload.model_fields_set
        or payload.criterion_scores is None
    ):
        return None
    return [
        ScoreInput(
            criterion_id=item.criterion_id,
            awarded_score=item.awarded_score,
        )
        for item in payload.criterion_scores
    ]


def _criterion_score_read(row) -> CriterionScoreRead:
    return CriterionScoreRead(
        criterion_id=row.criterion.id,
        title=row.criterion.title,
        max_score=float(row.criterion.max_score),
        weight_percent=float(row.criterion.weight_percent),
        display_order=row.criterion.display_order,
        awarded_score=float(row.awarded_score),
    )


def _staff_read(detail: EvaluationDetail) -> StaffEvaluationRead:
    evaluation = detail.evaluation
    return StaffEvaluationRead(
        id=evaluation.id,
        session_id=detail.session.id,
        slot_id=detail.slot.id,
        evaluator_id=evaluation.evaluator_id,
        finalized=evaluation.finalized_at is not None,
        raw_weighted_score=(
            float(evaluation.raw_weighted_score)
            if evaluation.raw_weighted_score is not None
            else None
        ),
        penalty_percent=float(evaluation.penalty_percent),
        penalty_applied=evaluation.penalty_applied,
        penalty_overridden=evaluation.penalty_overridden,
        final_score=(
            float(evaluation.final_score)
            if evaluation.final_score is not None
            else None
        ),
        feedback_notes=evaluation.feedback_notes,
        finalized_at=evaluation.finalized_at,
        criterion_scores=[
            _criterion_score_read(row) for row in detail.scores
        ],
        created_at=evaluation.created_at,
        updated_at=evaluation.updated_at,
    )


def _student_read(detail: EvaluationDetail) -> StudentEvaluationRead:
    evaluation = detail.evaluation
    assert evaluation.finalized_at is not None
    return StudentEvaluationRead(
        id=evaluation.id,
        session_id=detail.session.id,
        slot_id=detail.slot.id,
        raw_weighted_score=(
            float(evaluation.raw_weighted_score)
            if evaluation.raw_weighted_score is not None
            else None
        ),
        penalty_percent=float(evaluation.penalty_percent),
        penalty_applied=evaluation.penalty_applied,
        final_score=(
            float(evaluation.final_score)
            if evaluation.final_score is not None
            else None
        ),
        finalized_at=evaluation.finalized_at,
        criterion_scores=[
            _criterion_score_read(row) for row in detail.scores
        ],
    )


@router.put(
    "/{session_id}/slots/{slot_id}/evaluation",
    response_model=StaffEvaluationRead,
)
def save_draft_evaluation(
    session_id: int,
    slot_id: int,
    payload: EvaluationDraftUpdate,
    db: DbSession,
    now: Now,
    current_user: StaffUser,
) -> StaffEvaluationRead:
    detail = evaluation_service.save_draft(
        db,
        session_id=session_id,
        slot_id=slot_id,
        actor=current_user,
        now=now,
        criterion_scores=score_inputs_from_payload(payload),
        feedback_notes=payload.feedback_notes,
        feedback_provided="feedback_notes" in payload.model_fields_set,
    )
    return _staff_read(detail)


@router.post(
    "/{session_id}/slots/{slot_id}/evaluation/corrections",
    response_model=StaffEvaluationRead,
)
def correct_finalized_evaluation(
    session_id: int,
    slot_id: int,
    payload: EvaluationCorrectionRequest,
    db: DbSession,
    now: Now,
    current_user: InstructorUser,
) -> StaffEvaluationRead:
    detail = evaluation_service.correct_finalized_evaluation(
        db,
        session_id=session_id,
        slot_id=slot_id,
        actor=current_user,
        now=now,
        reason=payload.reason,
        criterion_scores=score_inputs_from_payload(payload),
        feedback_notes=payload.feedback_notes,
        feedback_provided="feedback_notes" in payload.model_fields_set,
        penalty_percent=payload.penalty_percent,
        penalty_provided="penalty_percent" in payload.model_fields_set,
    )
    return _staff_read(detail)


@router.get(
    "/{session_id}/slots/{slot_id}/evaluation/audit-logs",
    response_model=list[ScoreAuditLogRead],
)
def read_score_audit_logs(
    session_id: int,
    slot_id: int,
    db: DbSession,
    current_user: StaffUser,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[ScoreAuditLogRead]:
    entries = evaluation_service.list_score_audit_logs(
        db,
        session_id=session_id,
        slot_id=slot_id,
        user=current_user,
        limit=limit,
        offset=offset,
    )
    return [ScoreAuditLogRead.model_validate(entry) for entry in entries]


@router.get(
    "/{session_id}/slots/{slot_id}/evaluation",
    response_model=StaffEvaluationRead,
)
def read_staff_evaluation(
    session_id: int,
    slot_id: int,
    db: DbSession,
    current_user: StaffUser,
) -> StaffEvaluationRead:
    detail = evaluation_service.get_staff_evaluation(
        db,
        session_id=session_id,
        slot_id=slot_id,
        user=current_user,
    )
    return _staff_read(detail)


@router.get(
    "/{session_id}/me/evaluation",
    response_model=StudentEvaluationRead,
)
def read_student_evaluation(
    session_id: int,
    db: DbSession,
    current_user: StudentUser,
) -> StudentEvaluationRead:
    detail = evaluation_service.get_student_evaluation(
        db,
        session_id=session_id,
        student=current_user,
    )
    return _student_read(detail)
