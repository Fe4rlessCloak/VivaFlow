from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import DbSession, Now, require_roles
from app.models.user import Role, User
from app.schemas.booking import ManualAssignmentRequest
from app.schemas.session import SlotRead
from app.services import bookings as booking_service

router = APIRouter(prefix="/sessions", tags=["bookings"])

StudentUser = Annotated[User, Depends(require_roles(Role.STUDENT))]
InstructorUser = Annotated[User, Depends(require_roles(Role.INSTRUCTOR))]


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
def cancel_booking(
    session_id: int,
    slot_id: int,
    db: DbSession,
    now: Now,
    current_user: StudentUser,
) -> SlotRead:
    slot = booking_service.cancel_booking(
        db,
        session_id=session_id,
        slot_id=slot_id,
        student=current_user,
        now=now,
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
