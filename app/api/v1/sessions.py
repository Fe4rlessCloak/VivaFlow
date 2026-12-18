from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession, Now, require_roles
from app.core.errors import AppError
from app.models.session import (
    EvaluationSession,
    Lane,
    SessionStatus,
    Slot,
    SlotStatus,
)
from app.models.user import Role, User
from app.schemas.session import (
    PublicLaneRead,
    PublicSessionRead,
    PublicSlotRead,
    SessionCreate,
    SessionRead,
    SessionUpdate,
)
from app.services.access import get_owned_session, session_not_found
from app.services.session_config import (
    ensure_draft,
    ensure_transition,
    validate_existing_breaks,
    validate_publishable,
)

router = APIRouter(prefix="/sessions", tags=["sessions"])

InstructorUser = Annotated[User, Depends(require_roles(Role.INSTRUCTOR))]


@router.post("", response_model=SessionRead, status_code=201)
def create_session(
    payload: SessionCreate,
    db: DbSession,
    now: Now,
    current_user: InstructorUser,
) -> SessionRead:
    session = EvaluationSession(
        instructor_id=current_user.id,
        title=payload.title,
        course_code=payload.course_code,
        start_time=payload.start_time,
        end_time=payload.end_time,
        slot_duration_mins=payload.slot_duration_mins,
        grace_minutes=payload.grace_minutes,
        requeue_window=payload.requeue_window,
        submission_deadline=payload.submission_deadline,
        penalty_tiers=[tier.model_dump() for tier in payload.penalty_tiers],
        status=SessionStatus.DRAFT.value,
        timezone=payload.timezone,
        created_at=now,
        updated_at=now,
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return SessionRead.model_validate(session)


@router.get("", response_model=list[SessionRead | PublicSessionRead])
def list_sessions(
    db: DbSession,
    current_user: CurrentUser,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[SessionRead | PublicSessionRead]:
    role = Role(current_user.role)
    if role == Role.INSTRUCTOR:
        sessions = db.scalars(
            select(EvaluationSession)
            .where(EvaluationSession.instructor_id == current_user.id)
            .order_by(EvaluationSession.id)
            .offset(offset)
            .limit(limit)
        ).all()
        return [SessionRead.model_validate(session) for session in sessions]

    if role == Role.TA:
        assigned_ids = select(Lane.session_id).where(
            Lane.ta_id == current_user.id
        )
        sessions = db.scalars(
            select(EvaluationSession)
            .where(EvaluationSession.id.in_(assigned_ids))
            .order_by(EvaluationSession.id)
            .offset(offset)
            .limit(limit)
        ).all()
        return [
            _ta_scoped_session_read(session, current_user.id)
            for session in sessions
        ]

    sessions = db.scalars(
        select(EvaluationSession)
        .where(EvaluationSession.status == SessionStatus.OPEN.value)
        .order_by(EvaluationSession.id)
        .offset(offset)
        .limit(limit)
    ).all()
    return [_public_session_read(session) for session in sessions]


@router.get("/{session_id}", response_model=SessionRead | PublicSessionRead)
def read_session(
    session_id: int,
    db: DbSession,
    current_user: CurrentUser,
) -> SessionRead | PublicSessionRead:
    session = db.get(EvaluationSession, session_id)
    if session is None:
        raise session_not_found()
    role = Role(current_user.role)
    if role == Role.INSTRUCTOR:
        if session.instructor_id != current_user.id:
            raise session_not_found()
        return SessionRead.model_validate(session)
    if role == Role.TA:
        if not any(
            lane.ta_id == current_user.id for lane in session.lanes
        ):
            raise session_not_found()
        return _ta_scoped_session_read(session, current_user.id)
    if session.status != SessionStatus.OPEN.value:
        raise session_not_found()
    return _public_session_read(session)


@router.patch("/{session_id}", response_model=SessionRead)
def update_session(
    session_id: int,
    payload: SessionUpdate,
    db: DbSession,
    now: Now,
    current_user: InstructorUser,
) -> SessionRead:
    session = get_owned_session(db, session_id, current_user)
    ensure_draft(session)

    updates = payload.model_dump(exclude_unset=True)
    if "penalty_tiers" in updates:
        tiers = updates["penalty_tiers"]
        updates["penalty_tiers"] = tiers if tiers is not None else []

    start_time = updates.get("start_time", session.start_time)
    end_time = updates.get("end_time", session.end_time)
    slot_duration_mins = updates.get(
        "slot_duration_mins", session.slot_duration_mins
    )
    if start_time >= end_time:
        raise AppError(422, "validation_error", "start_time must be before end_time.")

    validate_existing_breaks(
        session,
        start_time=start_time,
        end_time=end_time,
        slot_duration_mins=slot_duration_mins,
    )

    for field_name, value in updates.items():
        setattr(session, field_name, value)
    session.updated_at = now
    db.commit()
    db.refresh(session)
    return SessionRead.model_validate(session)


@router.delete("/{session_id}", status_code=204)
def delete_session(
    session_id: int,
    db: DbSession,
    current_user: InstructorUser,
) -> Response:
    session = get_owned_session(db, session_id, current_user)
    ensure_draft(session)
    db.delete(session)
    db.commit()
    return Response(status_code=204)


@router.post("/{session_id}/publish", response_model=SessionRead)
def publish_session(
    session_id: int,
    db: DbSession,
    now: Now,
    current_user: InstructorUser,
) -> SessionRead:
    session = get_owned_session(db, session_id, current_user)
    ensure_transition(session, SessionStatus.DRAFT, SessionStatus.OPEN)
    slot_plan = validate_publishable(session)
    for lane in session.lanes:
        for slot_number, scheduled_start in slot_plan[lane.id]:
            db.add(
                Slot(
                    session_id=session.id,
                    lane_id=lane.id,
                    student_id=None,
                    slot_number=slot_number,
                    queue_position=slot_number,
                    scheduled_start=scheduled_start,
                    booked_floor_start=scheduled_start,
                    estimated_start=scheduled_start,
                    status=SlotStatus.OPEN.value,
                    requeue_count=0,
                    created_at=now,
                    updated_at=now,
                )
            )
    session.status = SessionStatus.OPEN.value
    session.updated_at = now
    db.commit()
    db.expire(session, ["slots"])
    db.refresh(session)
    return SessionRead.model_validate(session)


@router.post("/{session_id}/start", response_model=SessionRead)
def start_session(
    session_id: int,
    db: DbSession,
    now: Now,
    current_user: InstructorUser,
) -> SessionRead:
    session = get_owned_session(db, session_id, current_user, lock=True)
    ensure_transition(session, SessionStatus.OPEN, SessionStatus.ACTIVE)
    session.status = SessionStatus.ACTIVE.value
    session.updated_at = now
    db.commit()
    db.refresh(session)
    return SessionRead.model_validate(session)


@router.post("/{session_id}/complete", response_model=SessionRead)
def complete_session(
    session_id: int,
    db: DbSession,
    now: Now,
    current_user: InstructorUser,
) -> SessionRead:
    session = get_owned_session(db, session_id, current_user)
    ensure_transition(session, SessionStatus.ACTIVE, SessionStatus.COMPLETED)
    blocking_statuses = (
        SlotStatus.WAITING.value,
        SlotStatus.CHECKED_IN.value,
        SlotStatus.IN_PROGRESS.value,
    )
    blocking_slots = db.scalars(
        select(Slot).where(
            Slot.session_id == session.id,
            Slot.status.in_(blocking_statuses),
        )
    ).all()
    if blocking_slots:
        raise AppError(
            409,
            "session_completion_blocked",
            "Evaluation Session cannot be completed while booked Slots are not "
            "terminal or a Slot is in progress.",
            details={"blocking_slot_count": len(blocking_slots)},
        )
    session.status = SessionStatus.COMPLETED.value
    session.updated_at = now
    db.commit()
    db.refresh(session)
    return SessionRead.model_validate(session)


def _ta_scoped_session_read(
    session: EvaluationSession, ta_id: int
) -> SessionRead:
    base = SessionRead.model_validate(session)
    own_lanes = [lane for lane in base.lanes if lane.ta_id == ta_id]
    own_lane_ids = {lane.id for lane in own_lanes}
    return base.model_copy(
        update={
            "lanes": own_lanes,
            "slots": [
                slot for slot in base.slots if slot.lane_id in own_lane_ids
            ],
        }
    )


def _public_session_read(session: EvaluationSession) -> PublicSessionRead:
    return PublicSessionRead(
        id=session.id,
        title=session.title,
        course_code=session.course_code,
        start_time=session.start_time,
        end_time=session.end_time,
        slot_duration_mins=session.slot_duration_mins,
        status=session.status_enum,
        timezone=session.timezone,
        lanes=[
            PublicLaneRead(
                id=lane.id,
                lane_order=lane.lane_order,
                ta_id=lane.ta_id,
                ta_full_name=lane.ta.full_name,
            )
            for lane in session.lanes
        ],
        slots=[
            PublicSlotRead(
                id=slot.id,
                lane_id=slot.lane_id,
                slot_number=slot.slot_number,
                scheduled_start=slot.scheduled_start,
                status=slot.status_enum,
            )
            for slot in session.slots
            if slot.status == SlotStatus.OPEN.value
        ],
    )
