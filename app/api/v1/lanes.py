from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy.exc import IntegrityError

from app.api.deps import DbSession, Now, require_roles
from app.core.errors import AppError
from app.models.session import BreakType, Lane, LaneBreak
from app.models.user import Role, User
from app.schemas.session import (
    LaneBreakCreate,
    LaneBreakRead,
    LaneBreakUpdate,
    LaneCreate,
    LaneRead,
    LaneUpdate,
)
from app.services.access import get_owned_session
from app.services.session_config import (
    ensure_draft,
    get_lane,
    get_scheduled_break,
    validate_break_against_session,
    validate_ta,
)

router = APIRouter(prefix="/sessions", tags=["sessions"])

InstructorUser = Annotated[User, Depends(require_roles(Role.INSTRUCTOR))]


def _ta_already_assigned() -> AppError:
    return AppError(
        409,
        "ta_already_assigned",
        "This TA already has a Lane in the Evaluation Session.",
    )


@router.get("/{session_id}/lanes", response_model=list[LaneRead])
def list_lanes(
    session_id: int,
    db: DbSession,
    current_user: InstructorUser,
) -> list[LaneRead]:
    session = get_owned_session(db, session_id, current_user)
    return [LaneRead.model_validate(lane) for lane in session.lanes]


@router.post("/{session_id}/lanes", response_model=LaneRead, status_code=201)
def create_lane(
    session_id: int,
    payload: LaneCreate,
    db: DbSession,
    now: Now,
    current_user: InstructorUser,
) -> LaneRead:
    session = get_owned_session(db, session_id, current_user)
    ensure_draft(session)
    validate_ta(db, payload.ta_id)
    if any(lane.ta_id == payload.ta_id for lane in session.lanes):
        raise _ta_already_assigned()

    lane_order = max((lane.lane_order for lane in session.lanes), default=0) + 1
    lane = Lane(
        session_id=session.id,
        ta_id=payload.ta_id,
        lane_order=lane_order,
        created_at=now,
        updated_at=now,
    )
    db.add(lane)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise _ta_already_assigned() from exc
    db.refresh(lane)
    return LaneRead.model_validate(lane)


@router.patch("/{session_id}/lanes/{lane_id}", response_model=LaneRead)
def update_lane(
    session_id: int,
    lane_id: int,
    payload: LaneUpdate,
    db: DbSession,
    now: Now,
    current_user: InstructorUser,
) -> LaneRead:
    session = get_owned_session(db, session_id, current_user)
    ensure_draft(session)
    lane = get_lane(db, session, lane_id)
    assert payload.ta_id is not None
    validate_ta(db, payload.ta_id)
    if any(
        other.id != lane.id and other.ta_id == payload.ta_id
        for other in session.lanes
    ):
        raise _ta_already_assigned()
    lane.ta_id = payload.ta_id
    lane.updated_at = now
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise _ta_already_assigned() from exc
    db.refresh(lane)
    return LaneRead.model_validate(lane)


@router.delete("/{session_id}/lanes/{lane_id}", status_code=204)
def delete_lane(
    session_id: int,
    lane_id: int,
    db: DbSession,
    current_user: InstructorUser,
) -> Response:
    session = get_owned_session(db, session_id, current_user)
    ensure_draft(session)
    lane = get_lane(db, session, lane_id)
    db.delete(lane)
    db.commit()
    return Response(status_code=204)


@router.post(
    "/{session_id}/lanes/{lane_id}/breaks",
    response_model=LaneBreakRead,
    status_code=201,
)
def create_lane_break(
    session_id: int,
    lane_id: int,
    payload: LaneBreakCreate,
    db: DbSession,
    now: Now,
    current_user: InstructorUser,
) -> LaneBreakRead:
    session = get_owned_session(db, session_id, current_user)
    ensure_draft(session)
    lane = get_lane(db, session, lane_id)
    scheduled_breaks = [
        lane_break
        for lane_break in lane.breaks
        if lane_break.break_type == BreakType.SCHEDULED.value
    ]
    if len(scheduled_breaks) >= 2:
        raise AppError(
            409,
            "break_limit_exceeded",
            "A Lane can have at most 2 scheduled Breaks.",
        )
    validate_break_against_session(
        session,
        after_slot_number=payload.after_slot_number,
        duration_mins=payload.duration_mins,
        starts_at=payload.starts_at,
        ends_at=payload.ends_at,
    )

    lane_break = LaneBreak(
        lane_id=lane.id,
        break_type=BreakType.SCHEDULED.value,
        after_slot_number=payload.after_slot_number,
        duration_mins=payload.duration_mins,
        starts_at=payload.starts_at,
        ends_at=payload.ends_at,
        created_at=now,
        updated_at=now,
    )
    db.add(lane_break)
    db.commit()
    db.refresh(lane_break)
    return LaneBreakRead.model_validate(lane_break)


@router.patch(
    "/{session_id}/lanes/{lane_id}/breaks/{break_id}",
    response_model=LaneBreakRead,
)
def update_lane_break(
    session_id: int,
    lane_id: int,
    break_id: int,
    payload: LaneBreakUpdate,
    db: DbSession,
    now: Now,
    current_user: InstructorUser,
) -> LaneBreakRead:
    session = get_owned_session(db, session_id, current_user)
    ensure_draft(session)
    lane = get_lane(db, session, lane_id)
    lane_break = get_scheduled_break(db, lane, break_id)
    fields_set = payload.model_fields_set

    if "starts_at" in fields_set or "ends_at" in fields_set:
        existing_is_window = lane_break.after_slot_number is None
        after_slot_number = None
        duration_mins = None
        starts_at = (
            payload.starts_at
            if "starts_at" in fields_set
            else (lane_break.starts_at if existing_is_window else None)
        )
        ends_at = (
            payload.ends_at
            if "ends_at" in fields_set
            else (lane_break.ends_at if existing_is_window else None)
        )
        if starts_at is None or ends_at is None:
            raise AppError(
                422,
                "validation_error",
                "Clock-window breaks require both starts_at and ends_at.",
            )
        if starts_at >= ends_at:
            raise AppError(422, "validation_error", "starts_at must be before ends_at.")
    elif "after_slot_number" in fields_set or "duration_mins" in fields_set:
        existing_is_after_slot = lane_break.after_slot_number is not None
        starts_at = None
        ends_at = None
        after_slot_number = (
            payload.after_slot_number
            if "after_slot_number" in fields_set
            else (
                lane_break.after_slot_number
                if existing_is_after_slot
                else None
            )
        )
        duration_mins = (
            payload.duration_mins
            if "duration_mins" in fields_set
            else (lane_break.duration_mins if existing_is_after_slot else None)
        )
        if after_slot_number is None:
            raise AppError(
                422,
                "validation_error",
                "after_slot_number is required for after-slot breaks.",
            )
        if duration_mins is None:
            raise AppError(
                422,
                "validation_error",
                "After-slot breaks require duration_mins.",
            )
    else:
        raise AppError(
            422,
            "validation_error",
            "At least one break field must be provided.",
        )

    validate_break_against_session(
        session,
        after_slot_number=after_slot_number,
        duration_mins=duration_mins,
        starts_at=starts_at,
        ends_at=ends_at,
    )

    lane_break.after_slot_number = after_slot_number
    lane_break.duration_mins = duration_mins
    lane_break.starts_at = starts_at
    lane_break.ends_at = ends_at
    lane_break.updated_at = now
    db.commit()
    db.refresh(lane_break)
    return LaneBreakRead.model_validate(lane_break)


@router.delete(
    "/{session_id}/lanes/{lane_id}/breaks/{break_id}", status_code=204
)
def delete_lane_break(
    session_id: int,
    lane_id: int,
    break_id: int,
    db: DbSession,
    current_user: InstructorUser,
) -> Response:
    session = get_owned_session(db, session_id, current_user)
    ensure_draft(session)
    lane = get_lane(db, session, lane_id)
    lane_break = get_scheduled_break(db, lane, break_id)
    db.delete(lane_break)
    db.commit()
    return Response(status_code=204)
