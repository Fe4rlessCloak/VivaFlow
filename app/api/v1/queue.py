from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import DbSession, Now, require_roles
from app.models.user import Role, User
from app.schemas.queue import QueueEventRead
from app.schemas.session import SlotRead
from app.services import live_queue as queue_service

router = APIRouter(prefix="/sessions", tags=["queue"])

StudentUser = Annotated[User, Depends(require_roles(Role.STUDENT))]
StaffUser = Annotated[User, Depends(require_roles(Role.TA, Role.INSTRUCTOR))]


@router.post(
    "/{session_id}/slots/{slot_id}/check-in",
    response_model=SlotRead,
)
def check_in(
    session_id: int,
    slot_id: int,
    db: DbSession,
    now: Now,
    current_user: StudentUser,
) -> SlotRead:
    slot = queue_service.check_in_slot(
        db,
        session_id=session_id,
        slot_id=slot_id,
        student=current_user,
        now=now,
    )
    return SlotRead.model_validate(slot)


@router.get(
    "/{session_id}/lanes/{lane_id}/queue-events",
    response_model=list[QueueEventRead],
)
def list_queue_events(
    session_id: int,
    lane_id: int,
    db: DbSession,
    current_user: StaffUser,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[QueueEventRead]:
    events = queue_service.list_queue_events(
        db,
        session_id=session_id,
        lane_id=lane_id,
        user=current_user,
        limit=limit,
        offset=offset,
    )
    return [QueueEventRead.model_validate(event) for event in events]
