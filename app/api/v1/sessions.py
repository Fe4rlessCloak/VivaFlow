from datetime import datetime, timedelta
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Response
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.api.deps import CurrentUser, DbSession, Now
from app.api.deps import require_roles
from app.core.errors import AppError
from app.models.session import (
    BreakType,
    EvaluationSession,
    Lane,
    LaneBreak,
    RubricCriterion,
    SessionStatus,
    Slot,
    SlotStatus,
)
from app.models.user import Role, User
from app.services.scheduling import BreakSpec, generate_lane_slots
from app.schemas.session import (
    LaneBreakCreate,
    LaneBreakRead,
    LaneBreakUpdate,
    LaneCreate,
    LaneRead,
    LaneUpdate,
    PenaltyTier,
    PublicLaneRead,
    PublicSessionRead,
    PublicSlotRead,
    RubricConfigResponse,
    RubricCriterionCreate,
    RubricCriterionRead,
    RubricCriterionUpdate,
    RubricReorderRequest,
    SessionCreate,
    SessionRead,
    SessionUpdate,
)

router = APIRouter(prefix="/sessions", tags=["sessions"])

InstructorUser = Annotated[User, Depends(require_roles(Role.INSTRUCTOR))]


def _session_not_found() -> AppError:
    return AppError(404, "session_not_found", "Evaluation session not found.")


def _ensure_draft(session: EvaluationSession) -> None:
    if session.status != SessionStatus.DRAFT.value:
        raise AppError(
            409,
            "session_not_draft",
            "Evaluation session configuration can only be changed while draft.",
        )


def _ensure_transition(
    session: EvaluationSession, expected: SessionStatus, target: SessionStatus
) -> None:
    if session.status != expected.value:
        raise AppError(
            409,
            "invalid_session_transition",
            f"Cannot transition Evaluation Session from '{session.status}' "
            f"to '{target.value}'.",
        )


def _get_owned_session(
    db: Session, session_id: int, instructor: User
) -> EvaluationSession:
    session = db.scalar(
        select(EvaluationSession).where(
            EvaluationSession.id == session_id,
            EvaluationSession.instructor_id == instructor.id,
        )
    )
    if session is None:
        raise _session_not_found()
    return session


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
) -> list[SessionRead | PublicSessionRead]:
    role = Role(current_user.role)
    if role == Role.INSTRUCTOR:
        sessions = db.scalars(
            select(EvaluationSession)
            .where(EvaluationSession.instructor_id == current_user.id)
            .order_by(EvaluationSession.id)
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
        ).all()
        return [
            _ta_scoped_session_read(session, current_user.id)
            for session in sessions
        ]

    sessions = db.scalars(
        select(EvaluationSession)
        .where(EvaluationSession.status == SessionStatus.OPEN.value)
        .order_by(EvaluationSession.id)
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
        raise _session_not_found()
    role = Role(current_user.role)
    if role == Role.INSTRUCTOR:
        if session.instructor_id != current_user.id:
            raise _session_not_found()
        return SessionRead.model_validate(session)
    if role == Role.TA:
        if not any(
            lane.ta_id == current_user.id for lane in session.lanes
        ):
            raise _session_not_found()
        return _ta_scoped_session_read(session, current_user.id)
    if session.status != SessionStatus.OPEN.value:
        raise _session_not_found()
    return _public_session_read(session)


@router.patch("/{session_id}", response_model=SessionRead)
def update_session(
    session_id: int,
    payload: SessionUpdate,
    db: DbSession,
    now: Now,
    current_user: InstructorUser,
) -> SessionRead:
    session = _get_owned_session(db, session_id, current_user)
    _ensure_draft(session)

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

    _validate_existing_breaks(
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
    session = _get_owned_session(db, session_id, current_user)
    _ensure_draft(session)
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
    session = _get_owned_session(db, session_id, current_user)
    _ensure_transition(session, SessionStatus.DRAFT, SessionStatus.OPEN)
    slot_plan = _validate_publishable(session)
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
    session = _get_owned_session(db, session_id, current_user)
    _ensure_transition(session, SessionStatus.OPEN, SessionStatus.ACTIVE)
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
    session = _get_owned_session(db, session_id, current_user)
    _ensure_transition(session, SessionStatus.ACTIVE, SessionStatus.COMPLETED)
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
            "terminal or a viva is in progress.",
            details={"blocking_slot_count": len(blocking_slots)},
        )
    session.status = SessionStatus.COMPLETED.value
    session.updated_at = now
    db.commit()
    db.refresh(session)
    return SessionRead.model_validate(session)


@router.get("/{session_id}/rubric-criteria", response_model=RubricConfigResponse)
def list_rubric_criteria(
    session_id: int,
    db: DbSession,
    current_user: InstructorUser,
) -> RubricConfigResponse:
    session = _get_owned_session(db, session_id, current_user)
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
    session = _get_owned_session(db, session_id, current_user)
    _ensure_draft(session)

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
    session = _get_owned_session(db, session_id, current_user)
    _ensure_draft(session)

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
    session = _get_owned_session(db, session_id, current_user)
    _ensure_draft(session)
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
    session = _get_owned_session(db, session_id, current_user)
    _ensure_draft(session)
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


@router.get("/{session_id}/lanes", response_model=list[LaneRead])
def list_lanes(
    session_id: int,
    db: DbSession,
    current_user: InstructorUser,
) -> list[LaneRead]:
    session = _get_owned_session(db, session_id, current_user)
    return [LaneRead.model_validate(lane) for lane in session.lanes]


@router.post("/{session_id}/lanes", response_model=LaneRead, status_code=201)
def create_lane(
    session_id: int,
    payload: LaneCreate,
    db: DbSession,
    now: Now,
    current_user: InstructorUser,
) -> LaneRead:
    session = _get_owned_session(db, session_id, current_user)
    _ensure_draft(session)
    _validate_ta(db, payload.ta_id)
    if any(lane.ta_id == payload.ta_id for lane in session.lanes):
        raise AppError(
            409,
            "ta_already_assigned",
            "This TA already has a Lane in the session.",
        )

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
        raise AppError(
            409,
            "ta_already_assigned",
            "This TA already has a Lane in the session.",
        ) from exc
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
    session = _get_owned_session(db, session_id, current_user)
    _ensure_draft(session)
    lane = _get_lane(db, session, lane_id)
    assert payload.ta_id is not None
    _validate_ta(db, payload.ta_id)
    if any(
        other.id != lane.id and other.ta_id == payload.ta_id
        for other in session.lanes
    ):
        raise AppError(
            409,
            "ta_already_assigned",
            "This TA already has a Lane in the session.",
        )
    lane.ta_id = payload.ta_id
    lane.updated_at = now
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise AppError(
            409,
            "ta_already_assigned",
            "This TA already has a Lane in the session.",
        ) from exc
    db.refresh(lane)
    return LaneRead.model_validate(lane)


@router.delete("/{session_id}/lanes/{lane_id}", status_code=204)
def delete_lane(
    session_id: int,
    lane_id: int,
    db: DbSession,
    current_user: InstructorUser,
) -> Response:
    session = _get_owned_session(db, session_id, current_user)
    _ensure_draft(session)
    lane = _get_lane(db, session, lane_id)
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
    session = _get_owned_session(db, session_id, current_user)
    _ensure_draft(session)
    lane = _get_lane(db, session, lane_id)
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
    _validate_break_against_session(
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
    session = _get_owned_session(db, session_id, current_user)
    _ensure_draft(session)
    lane = _get_lane(db, session, lane_id)
    lane_break = _get_break(db, lane, break_id)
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

    _validate_break_against_session(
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
    session = _get_owned_session(db, session_id, current_user)
    _ensure_draft(session)
    lane = _get_lane(db, session, lane_id)
    lane_break = _get_break(db, lane, break_id)
    db.delete(lane_break)
    db.commit()
    return Response(status_code=204)


def _validate_publishable(
    session: EvaluationSession,
) -> dict[int, list[tuple[int, datetime]]]:
    if not session.lanes:
        raise AppError(
            422,
            "no_lanes",
            "At least one TA/Lane is required to publish an Evaluation Session.",
        )
    if session.rubric_weight_total != Decimal("100"):
        raise AppError(
            422,
            "rubric_weights_not_100",
            "Rubric Criterion weights must total exactly 100%.",
            details={"weight_total": float(session.rubric_weight_total)},
        )
    if not _stored_penalty_tiers_valid(session.penalty_tiers):
        raise AppError(
            422,
            "invalid_penalty_tiers",
            "Late Penalty tiers are invalid.",
        )
    if session.submission_deadline is None:
        raise AppError(
            422,
            "submission_deadline_required",
            "Submission Deadline is required to publish an Evaluation Session.",
        )

    slot_plan: dict[int, list[tuple[int, datetime]]] = {}
    for lane in session.lanes:
        break_specs: list[BreakSpec] = []
        for lane_break in lane.breaks:
            if lane_break.break_type != BreakType.SCHEDULED.value:
                continue
            try:
                _validate_break_against_session(
                    session,
                    after_slot_number=lane_break.after_slot_number,
                    duration_mins=lane_break.duration_mins,
                    starts_at=lane_break.starts_at,
                    ends_at=lane_break.ends_at,
                )
            except AppError as exc:
                raise AppError(
                    422,
                    "invalid_scheduled_break",
                    "Scheduled Breaks must fit within the session window.",
                ) from exc
            break_specs.append(
                BreakSpec(
                    after_slot_number=lane_break.after_slot_number,
                    duration_mins=lane_break.duration_mins,
                    starts_at=lane_break.starts_at,
                    ends_at=lane_break.ends_at,
                )
            )
        lane_slots = generate_lane_slots(
            window_start=session.start_time,
            window_end=session.end_time,
            slot_duration_mins=session.slot_duration_mins,
            breaks=break_specs,
        )
        if not lane_slots:
            raise AppError(
                422,
                "window_too_short",
                "The session window cannot fit at least one Slot for every Lane.",
            )
        slot_plan[lane.id] = lane_slots
    return slot_plan


def _stored_penalty_tiers_valid(tiers: object) -> bool:
    if not isinstance(tiers, list):
        return False
    previous: int | None = None
    for item in tiers:
        try:
            tier = PenaltyTier.model_validate(item)
        except ValidationError:
            return False
        if previous is not None and tier.min_late_minutes <= previous:
            return False
        previous = tier.min_late_minutes
    return True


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
        status=SessionStatus(session.status),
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
                status=SlotStatus(slot.status),
            )
            for slot in session.slots
            if slot.status == SlotStatus.OPEN.value
        ],
    )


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


def _validate_ta(db: Session, ta_id: int) -> None:
    user = db.get(User, ta_id)
    if user is None or user.role != Role.TA.value:
        raise AppError(422, "invalid_ta", "Assigned TA must be an existing TA account.")


def _get_lane(db: Session, session: EvaluationSession, lane_id: int) -> Lane:
    lane = db.scalar(
        select(Lane).where(Lane.id == lane_id, Lane.session_id == session.id)
    )
    if lane is None:
        raise AppError(404, "lane_not_found", "Lane not found.")
    return lane


def _get_break(db: Session, lane: Lane, break_id: int) -> LaneBreak:
    lane_break = db.scalar(
        select(LaneBreak).where(
            LaneBreak.id == break_id,
            LaneBreak.lane_id == lane.id,
            LaneBreak.break_type == BreakType.SCHEDULED.value,
        )
    )
    if lane_break is None:
        raise AppError(404, "break_not_found", "Scheduled Break not found.")
    return lane_break


def _validate_break_against_session(
    session: EvaluationSession,
    *,
    after_slot_number: int | None,
    duration_mins: int | None,
    starts_at,
    ends_at,
) -> None:
    if after_slot_number is not None:
        if duration_mins is None or duration_mins < 1:
            raise AppError(
                422,
                "validation_error",
                "After-slot breaks require a positive duration_mins.",
            )
        needed = timedelta(
            minutes=after_slot_number * session.slot_duration_mins
            + duration_mins
        )
        if needed > session.end_time - session.start_time:
            raise AppError(
                422,
                "validation_error",
                "Scheduled Break after_slot_number and duration_mins do not fit "
                "within the session window.",
            )
        return
    if duration_mins is not None:
        raise AppError(
            422,
            "validation_error",
            "Clock-window breaks must not specify duration_mins.",
        )
    if starts_at is None or ends_at is None or starts_at >= ends_at:
        raise AppError(422, "validation_error", "Invalid Break clock window.")
    if starts_at < session.start_time or ends_at > session.end_time:
        raise AppError(
            422,
            "validation_error",
            "Scheduled Break clock window must lie within the session window.",
        )


def _validate_existing_breaks(
    session: EvaluationSession,
    *,
    start_time,
    end_time,
    slot_duration_mins: int,
) -> None:
    window = end_time - start_time
    for lane in session.lanes:
        for lane_break in lane.breaks:
            if lane_break.break_type != BreakType.SCHEDULED.value:
                continue
            if lane_break.after_slot_number is not None:
                if lane_break.duration_mins is None:
                    raise AppError(
                        422,
                        "validation_error",
                        "Existing after-slot Breaks must have a duration_mins.",
                    )
                needed = timedelta(
                    minutes=lane_break.after_slot_number * slot_duration_mins
                    + lane_break.duration_mins
                )
                if needed > window:
                    raise AppError(
                        422,
                        "validation_error",
                        "Existing scheduled Breaks no longer fit within the "
                        "session window.",
                    )
            else:
                if (
                    lane_break.starts_at is None
                    or lane_break.ends_at is None
                    or lane_break.starts_at < start_time
                    or lane_break.ends_at > end_time
                ):
                    raise AppError(
                        422,
                        "validation_error",
                        "Existing scheduled Break clock windows must lie within "
                        "the session window.",
                    )
