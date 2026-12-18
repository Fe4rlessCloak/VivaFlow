from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import DbSession, Now, require_roles
from app.models.session import SessionStatus, Slot, SlotStatus
from app.models.user import Role, User
from app.schemas.evaluation import CompleteVivaRequest
from app.schemas.queue import (
    LaneQueueRead,
    LiveBreakCreate,
    LiveBreakRead,
    QueueEventRead,
    QueueOverrideRequest,
    StaffQueueSlotRead,
    StudentLiveSlotRead,
    StudentLiveViewRead,
)
from app.schemas.session import SlotRead
from app.services import live_queue as queue_service
from app.services.evaluations import ScoreInput

router = APIRouter(prefix="/sessions", tags=["queue"])

StudentUser = Annotated[User, Depends(require_roles(Role.STUDENT))]
StaffUser = Annotated[User, Depends(require_roles(Role.TA, Role.INSTRUCTOR))]


def _staff_slot_read(slot: Slot) -> StaffQueueSlotRead:
    student = slot.student
    return StaffQueueSlotRead(
        id=slot.id,
        lane_id=slot.lane_id,
        slot_number=slot.slot_number,
        queue_position=slot.queue_position,
        status=SlotStatus(slot.status),
        scheduled_start=slot.scheduled_start,
        estimated_start=slot.estimated_start,
        check_in_time=slot.check_in_time,
        actual_start=slot.actual_start,
        actual_end=slot.actual_end,
        requeue_count=slot.requeue_count,
        student_id=slot.student_id,
        student_full_name=student.full_name if student is not None else None,
        student_registration_number=(
            student.registration_number if student is not None else None
        ),
        student_email=student.email if student is not None else None,
    )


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


@router.post(
    "/{session_id}/slots/{slot_id}/start",
    response_model=SlotRead,
)
def start_viva(
    session_id: int,
    slot_id: int,
    db: DbSession,
    now: Now,
    current_user: StaffUser,
) -> SlotRead:
    slot = queue_service.start_slot(
        db,
        session_id=session_id,
        slot_id=slot_id,
        actor=current_user,
        now=now,
    )
    return SlotRead.model_validate(slot)


@router.post(
    "/{session_id}/slots/{slot_id}/complete",
    response_model=SlotRead,
)
def complete_viva(
    session_id: int,
    slot_id: int,
    db: DbSession,
    now: Now,
    current_user: StaffUser,
    payload: CompleteVivaRequest | None = None,
) -> SlotRead:
    score_inputs: list[ScoreInput] | None = None
    if payload is not None and payload.criterion_scores is not None:
        score_inputs = [
            ScoreInput(
                criterion_id=item.criterion_id,
                awarded_score=item.awarded_score,
            )
            for item in payload.criterion_scores
        ]
    slot = queue_service.complete_slot(
        db,
        session_id=session_id,
        slot_id=slot_id,
        actor=current_user,
        now=now,
        score_inputs=score_inputs,
        feedback_notes=payload.feedback_notes if payload is not None else None,
        feedback_provided=(
            payload is not None
            and "feedback_notes" in payload.model_fields_set
        ),
    )
    return SlotRead.model_validate(slot)


@router.get(
    "/{session_id}/lanes/{lane_id}/queue",
    response_model=LaneQueueRead,
)
def read_lane_queue(
    session_id: int,
    lane_id: int,
    db: DbSession,
    now: Now,
    current_user: StaffUser,
) -> LaneQueueRead:
    snapshot = queue_service.get_lane_queue(
        db,
        session_id=session_id,
        lane_id=lane_id,
        user=current_user,
        now=now,
    )
    return LaneQueueRead(
        session_id=snapshot.session.id,
        lane_id=snapshot.lane.id,
        lane_order=snapshot.lane.lane_order,
        ta_id=snapshot.lane.ta_id,
        ta_full_name=snapshot.lane.ta.full_name,
        session_status=SessionStatus(snapshot.session.status),
        slot_duration_mins=snapshot.session.slot_duration_mins,
        now=snapshot.now,
        on_break=snapshot.on_break,
        break_ends_at=snapshot.break_ends_at,
        break_status=snapshot.break_status,
        pending_break_ends_at=snapshot.pending_break_ends_at,
        in_progress_slot_id=snapshot.projection.in_progress_slot_id,
        current_projected_end=snapshot.projection.in_progress_projected_end,
        next_unresolved_slot_id=snapshot.projection.next_unresolved_slot_id,
        slots=[_staff_slot_read(slot) for slot in snapshot.slots],
    )


@router.get(
    "/{session_id}/me/live",
    response_model=StudentLiveViewRead,
)
def read_student_live_view(
    session_id: int,
    db: DbSession,
    now: Now,
    current_user: StudentUser,
) -> StudentLiveViewRead:
    snapshot = queue_service.get_student_live_view(
        db,
        session_id=session_id,
        student=current_user,
        now=now,
    )
    return StudentLiveViewRead(
        session_id=snapshot.session.id,
        lane_id=snapshot.lane.id,
        position=snapshot.position,
        estimated_start=snapshot.estimated_start,
        viva_in_progress=snapshot.viva_in_progress,
        current_projected_end=snapshot.current_projected_end,
        on_break=snapshot.on_break,
        break_ends_at=snapshot.break_ends_at,
        break_status=snapshot.break_status,
        pending_break_ends_at=snapshot.pending_break_ends_at,
        slot=StudentLiveSlotRead.model_validate(snapshot.slot),
    )


@router.post(
    "/{session_id}/lanes/{lane_id}/live-breaks",
    response_model=LiveBreakRead,
    status_code=201,
)
def create_live_break(
    session_id: int,
    lane_id: int,
    payload: LiveBreakCreate,
    db: DbSession,
    now: Now,
    current_user: StaffUser,
) -> LiveBreakRead:
    lane_break = queue_service.post_live_break(
        db,
        session_id=session_id,
        lane_id=lane_id,
        actor=current_user,
        now=now,
        duration_mins=payload.duration_mins,
        note=payload.note,
    )
    return LiveBreakRead.model_validate(lane_break)


@router.post(
    "/{session_id}/lanes/{lane_id}/live-breaks/{break_id}/end",
    response_model=LiveBreakRead,
)
def end_live_break(
    session_id: int,
    lane_id: int,
    break_id: int,
    db: DbSession,
    now: Now,
    current_user: StaffUser,
) -> LiveBreakRead:
    lane_break = queue_service.end_live_break(
        db,
        session_id=session_id,
        lane_id=lane_id,
        break_id=break_id,
        actor=current_user,
        now=now,
    )
    return LiveBreakRead.model_validate(lane_break)


@router.post(
    "/{session_id}/lanes/{lane_id}/live-breaks/{break_id}/cancel",
    response_model=LiveBreakRead,
)
def cancel_live_break(
    session_id: int,
    lane_id: int,
    break_id: int,
    db: DbSession,
    now: Now,
    current_user: StaffUser,
) -> LiveBreakRead:
    lane_break = queue_service.cancel_live_break(
        db,
        session_id=session_id,
        lane_id=lane_id,
        break_id=break_id,
        actor=current_user,
        now=now,
    )
    return LiveBreakRead.model_validate(lane_break)


@router.get(
    "/{session_id}/lanes/{lane_id}/queue-events",
    response_model=list[QueueEventRead],
)
def list_queue_events(
    session_id: int,
    lane_id: int,
    db: DbSession,
    now: Now,
    current_user: StaffUser,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[QueueEventRead]:
    events = queue_service.list_queue_events(
        db,
        session_id=session_id,
        lane_id=lane_id,
        user=current_user,
        now=now,
        limit=limit,
        offset=offset,
    )
    return [QueueEventRead.model_validate(event) for event in events]


@router.post(
    "/{session_id}/slots/{slot_id}/no-show",
    response_model=SlotRead,
)
def override_no_show(
    session_id: int,
    slot_id: int,
    payload: QueueOverrideRequest,
    db: DbSession,
    now: Now,
    current_user: StaffUser,
) -> SlotRead:
    slot = queue_service.manual_mark_no_show(
        db,
        session_id=session_id,
        slot_id=slot_id,
        actor=current_user,
        reason=payload.reason,
        now=now,
    )
    return SlotRead.model_validate(slot)


@router.post(
    "/{session_id}/slots/{slot_id}/requeue",
    response_model=SlotRead,
)
def override_requeue(
    session_id: int,
    slot_id: int,
    payload: QueueOverrideRequest,
    db: DbSession,
    now: Now,
    current_user: StaffUser,
) -> SlotRead:
    slot = queue_service.manual_requeue_slot(
        db,
        session_id=session_id,
        slot_id=slot_id,
        actor=current_user,
        reason=payload.reason,
        now=now,
    )
    return SlotRead.model_validate(slot)


@router.post(
    "/{session_id}/slots/{slot_id}/reinstate",
    response_model=SlotRead,
)
def override_reinstate(
    session_id: int,
    slot_id: int,
    payload: QueueOverrideRequest,
    db: DbSession,
    now: Now,
    current_user: StaffUser,
) -> SlotRead:
    slot = queue_service.manual_reinstate_slot(
        db,
        session_id=session_id,
        slot_id=slot_id,
        actor=current_user,
        reason=payload.reason,
        now=now,
    )
    return SlotRead.model_validate(slot)
