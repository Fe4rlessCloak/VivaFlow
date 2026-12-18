from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import DbSession, Now, require_roles
from app.core.errors import AppError
from app.models.session import EvaluationSession, RubricCriterion
from app.models.user import Role, User
from app.schemas.session import (
    RubricConfigResponse,
    RubricCriterionCreate,
    RubricCriterionRead,
    RubricCriterionUpdate,
    RubricReorderRequest,
)
from app.services.access import get_owned_session
from app.services.session_config import ensure_draft

router = APIRouter(prefix="/sessions", tags=["sessions"])

InstructorUser = Annotated[User, Depends(require_roles(Role.INSTRUCTOR))]


def _rubric_response(session: EvaluationSession) -> RubricConfigResponse:
    criteria = [
        RubricCriterionRead.model_validate(criterion)
        for criterion in session.rubric_criteria
    ]
    return RubricConfigResponse(
        rubric_criteria=criteria,
        weight_total=float(session.rubric_weight_total),
    )


def _ensure_display_order_available(
    session: EvaluationSession, display_order: int, *, exclude_id: int | None = None
) -> None:
    if any(
        criterion.id != exclude_id
        and criterion.display_order == display_order
        for criterion in session.rubric_criteria
    ):
        raise AppError(
            409,
            "display_order_conflict",
            "Another Rubric Criterion already uses this display_order.",
        )


def _get_criterion(
    db: Session, session: EvaluationSession, criterion_id: int
) -> RubricCriterion:
    criterion = db.scalar(
        select(RubricCriterion).where(
            RubricCriterion.id == criterion_id,
            RubricCriterion.session_id == session.id,
        )
    )
    if criterion is None:
        raise AppError(404, "rubric_criterion_not_found", "Rubric Criterion not found.")
    return criterion


@router.get("/{session_id}/rubric-criteria", response_model=RubricConfigResponse)
def list_rubric_criteria(
    session_id: int,
    db: DbSession,
    current_user: InstructorUser,
) -> RubricConfigResponse:
    session = get_owned_session(db, session_id, current_user)
    return _rubric_response(session)


@router.post(
    "/{session_id}/rubric-criteria",
    response_model=RubricCriterionRead,
    status_code=201,
)
def create_rubric_criterion(
    session_id: int,
    payload: RubricCriterionCreate,
    db: DbSession,
    now: Now,
    current_user: InstructorUser,
) -> RubricCriterionRead:
    session = get_owned_session(db, session_id, current_user)
    ensure_draft(session)

    if payload.display_order is None:
        display_order = max(
            (criterion.display_order for criterion in session.rubric_criteria),
            default=0,
        ) + 1
    else:
        display_order = payload.display_order
        _ensure_display_order_available(session, display_order)

    criterion = RubricCriterion(
        session_id=session.id,
        title=payload.title,
        max_score=payload.max_score,
        weight_percent=payload.weight_percent,
        display_order=display_order,
        created_at=now,
        updated_at=now,
    )
    db.add(criterion)
    db.commit()
    db.refresh(criterion)
    return RubricCriterionRead.model_validate(criterion)


@router.put("/{session_id}/rubric-criteria/reorder", response_model=RubricConfigResponse)
def reorder_rubric_criteria(
    session_id: int,
    payload: RubricReorderRequest,
    db: DbSession,
    now: Now,
    current_user: InstructorUser,
) -> RubricConfigResponse:
    session = get_owned_session(db, session_id, current_user)
    ensure_draft(session)

    criteria = list(session.rubric_criteria)
    existing_ids = {criterion.id for criterion in criteria}
    requested_ids = payload.criterion_ids
    if len(requested_ids) != len(set(requested_ids)) or set(requested_ids) != existing_ids:
        raise AppError(
            422,
            "validation_error",
            "criterion_ids must contain every rubric criterion exactly once.",
        )

    by_id = {criterion.id: criterion for criterion in criteria}
    for order, criterion_id in enumerate(requested_ids, start=1):
        criterion = by_id[criterion_id]
        criterion.display_order = order
        criterion.updated_at = now
    db.commit()
    db.refresh(session)
    return _rubric_response(session)


@router.patch(
    "/{session_id}/rubric-criteria/{criterion_id}",
    response_model=RubricCriterionRead,
)
def update_rubric_criterion(
    session_id: int,
    criterion_id: int,
    payload: RubricCriterionUpdate,
    db: DbSession,
    now: Now,
    current_user: InstructorUser,
) -> RubricCriterionRead:
    session = get_owned_session(db, session_id, current_user)
    ensure_draft(session)
    criterion = _get_criterion(db, session, criterion_id)

    updates = payload.model_dump(exclude_unset=True)
    if "display_order" in updates:
        _ensure_display_order_available(
            session, updates["display_order"], exclude_id=criterion.id
        )
    for field_name, value in updates.items():
        setattr(criterion, field_name, value)
    criterion.updated_at = now
    db.commit()
    db.refresh(criterion)
    return RubricCriterionRead.model_validate(criterion)


@router.delete(
    "/{session_id}/rubric-criteria/{criterion_id}", status_code=204
)
def delete_rubric_criterion(
    session_id: int,
    criterion_id: int,
    db: DbSession,
    now: Now,
    current_user: InstructorUser,
) -> Response:
    session = get_owned_session(db, session_id, current_user)
    ensure_draft(session)
    criterion = _get_criterion(db, session, criterion_id)
    db.delete(criterion)
    db.flush()
    remaining = db.scalars(
        select(RubricCriterion)
        .where(RubricCriterion.session_id == session.id)
        .order_by(RubricCriterion.display_order, RubricCriterion.id)
    ).all()
    for order, item in enumerate(remaining, start=1):
        item.display_order = order
        item.updated_at = now
    db.commit()
    return Response(status_code=204)
