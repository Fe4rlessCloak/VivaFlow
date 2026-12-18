from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import DbSession, Now, Rng, require_roles
from app.models.user import Role, User
from app.schemas.booking import (
    AutoAssignRequest,
    AutoAssignResponse,
    ManualAssignmentRequest,
)
from app.schemas.session import SlotRead
from app.services import auto_assign as auto_assign_service
from app.services import bookings as booking_service

router = APIRouter(prefix="/sessions", tags=["slots"])

StudentUser = Annotated[User, Depends(require_roles(Role.STUDENT))]
InstructorUser = Annotated[User, Depends(require_roles(Role.INSTRUCTOR))]
StaffUser = Annotated[User, Depends(require_roles(Role.INSTRUCTOR, Role.TA))]


@router.post("/{session_id}/slots/{slot_id}/book", response_model=SlotRead)
def book_slot(
    session_id: int,
    slot_id: int,
    db: DbSession,
    now: Now,
    current_user: StudentUser,
) -> SlotRead:
    slot = booking_service.book_slot(
        db,
        session_id=session_id,
        slot_id=slot_id,
        student=current_user,
        now=now,
    )
    return SlotRead.model_validate(slot)


@router.delete(
    "/{session_id}/slots/{slot_id}/booking", response_model=SlotRead
)
def cancel_slot(
    session_id: int,
    slot_id: int,
    db: DbSession,
    now: Now,
    current_user: StudentUser,
) -> SlotRead:
    slot = booking_service.cancel_slot(
        db,
        session_id=session_id,
        slot_id=slot_id,
        student=current_user,
        now=now,
    )
    return SlotRead.model_validate(slot)


@router.get("/{session_id}/me/slot", response_model=SlotRead)
def read_own_slot(
    session_id: int,
    db: DbSession,
    current_user: StudentUser,
) -> SlotRead:
    slot = booking_service.get_own_slot(
        db,
        session_id=session_id,
        student=current_user,
    )
    return SlotRead.model_validate(slot)


@router.put("/{session_id}/slots/{slot_id}/assignment", response_model=SlotRead)
def assign_slot(
    session_id: int,
    slot_id: int,
    payload: ManualAssignmentRequest,
    db: DbSession,
    now: Now,
    current_user: InstructorUser,
) -> SlotRead:
    slot = booking_service.assign_slot(
        db,
        session_id=session_id,
        slot_id=slot_id,
        instructor=current_user,
        student_id=payload.student_id,
        now=now,
    )
    return SlotRead.model_validate(slot)


@router.post("/{session_id}/auto-assign", response_model=AutoAssignResponse)
def auto_assign(
    session_id: int,
    payload: AutoAssignRequest,
    db: DbSession,
    now: Now,
    rng: Rng,
    current_user: StaffUser,
) -> AutoAssignResponse:
    return auto_assign_service.auto_assign(
        db,
        session_id=session_id,
        actor=current_user,
        entries=payload.entries,
        rng=rng,
        now=now,
    )
