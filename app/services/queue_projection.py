"""Lane projection glue and live queue read views."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.session import (
    EvaluationSession,
    Lane,
    Slot,
    SlotStatus,
    TERMINAL_SLOT_STATUS_VALUES,
    UNRESOLVED_SLOT_STATUS_VALUES,
)
from app.models.user import User
from app.services.access import (
    ensure_session_active,
    get_session,
    resolve_staff_lane,
    slot_not_booked,
)
from app.services.live_breaks import (
    BreakViewState,
    expire_finished_live_breaks,
    get_effective_break_end,
    lane_break_view_state,
)
from app.services.no_show_sweep import sweep_lane_no_shows
from app.services.queue_engine import LaneProjection, ProjectionSlot, project_lane


@dataclass
class LaneQueueSnapshot:
    session: EvaluationSession
    lane: Lane
    slots: list[Slot]
    projection: LaneProjection
    now: datetime
    break_state: BreakViewState


@dataclass
class StudentLiveSnapshot:
    session: EvaluationSession
    lane: Lane
    slot: Slot
    position: int | None
    estimated_start: datetime | None
    slot_in_progress: bool
    current_projected_end: datetime | None
    break_state: BreakViewState


def lock_lane_slots(db: Session, lane_id: int) -> list[Slot]:
    """Lock and return a Lane's Slots in deterministic queue order."""
    return list(
        db.scalars(
            select(Slot)
            .where(Slot.lane_id == lane_id)
            .order_by(Slot.queue_position, Slot.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
    )


def _projection_slot(slot: Slot) -> ProjectionSlot:
    return ProjectionSlot(
        id=slot.id,
        queue_position=slot.queue_position,
        scheduled_start=slot.scheduled_start,
        status=slot.status_enum,
        actual_start=slot.actual_start,
        actual_end=slot.actual_end,
        booked_floor_start=slot.booked_floor_start,
    )


def recalculate_lane(
    db: Session,
    *,
    session: EvaluationSession,
    lane: Lane,
    slots: list[Slot],
    now: datetime,
) -> LaneProjection:
    expire_finished_live_breaks(db, session=session, lane=lane, now=now)
    break_end = get_effective_break_end(
        lane, slots=slots, session=session, now=now
    )
    projection = project_lane(
        [_projection_slot(slot) for slot in slots],
        now=now,
        slot_duration_mins=session.slot_duration_mins,
        active_break_end=break_end,
    )
    for slot in slots:
        new_eta = projection.estimated_starts[slot.id]
        if slot.estimated_start != new_eta:
            slot.estimated_start = new_eta
            slot.updated_at = now
    return projection


def get_lane_queue(
    db: Session,
    *,
    session_id: int,
    lane_id: int,
    user: User,
    now: datetime,
) -> LaneQueueSnapshot:
    session, lane = resolve_staff_lane(
        db, session_id=session_id, lane_id=lane_id, user=user
    )
    ensure_session_active(session)
    slots = lock_lane_slots(db, lane.id)
    sweep_lane_no_shows(
        db, session=session, lane=lane, slots=slots, now=now
    )
    projection = recalculate_lane(
        db, session=session, lane=lane, slots=slots, now=now
    )
    break_state = lane_break_view_state(
        lane, slots=slots, session=session, now=now
    )
    db.commit()
    return LaneQueueSnapshot(
        session=session,
        lane=lane,
        slots=slots,
        projection=projection,
        now=now,
        break_state=break_state,
    )


def get_student_live_view(
    db: Session,
    *,
    session_id: int,
    student: User,
    now: datetime,
) -> StudentLiveSnapshot:
    session = get_session(db, session_id)
    ensure_session_active(session)

    initial = db.scalar(
        select(Slot).where(
            Slot.session_id == session.id,
            Slot.student_id == student.id,
        )
    )
    if initial is None:
        raise slot_not_booked()

    slots = lock_lane_slots(db, initial.lane_id)
    lane = db.get(Lane, initial.lane_id)
    assert lane is not None
    sweep_lane_no_shows(
        db, session=session, lane=lane, slots=slots, now=now
    )
    target_index = next(
        (index for index, slot in enumerate(slots) if slot.id == initial.id),
        None,
    )
    if target_index is None:
        raise slot_not_booked()
    target = slots[target_index]
    projection = recalculate_lane(
        db, session=session, lane=lane, slots=slots, now=now
    )
    break_state = lane_break_view_state(
        lane, slots=slots, session=session, now=now
    )

    if target.status in TERMINAL_SLOT_STATUS_VALUES:
        position: int | None = None
    else:
        ahead = sum(
            1
            for slot in slots[:target_index]
            if slot.status in UNRESOLVED_SLOT_STATUS_VALUES
        )
        position = ahead + 1

    estimated_start = projection.estimated_starts[target.id]
    slot_in_progress = projection.in_progress_slot_id is not None
    current_projected_end = projection.in_progress_projected_end
    db.commit()
    return StudentLiveSnapshot(
        session=session,
        lane=lane,
        slot=target,
        position=position,
        estimated_start=estimated_start,
        slot_in_progress=slot_in_progress,
        current_projected_end=current_projected_end,
        break_state=break_state,
    )
