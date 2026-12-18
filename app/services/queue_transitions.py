"""Check-in, start, and complete queue transitions."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.queue import QueueEventType
from app.models.session import (
    Lane,
    SessionStatus,
    Slot,
    SlotStatus,
    UNRESOLVED_SLOT_STATUS_VALUES,
)
from app.models.user import User
from app.services.access import (
    get_session,
    resolve_staff_slot_context,
    session_not_active,
    slot_not_found,
)
from app.services.live_breaks import (
    activate_pending_live_break,
    get_active_break_end,
    lane_on_break,
)
from app.services.no_show_sweep import sweep_lane_no_shows
from app.services.queue_errors import (
    slot_not_checked_in,
    slot_not_in_progress,
    slot_not_next,
    slot_not_waiting,
    slot_in_progress,
)
from app.services.queue_events import record_queue_event
from app.services.queue_projection import lock_lane_slots, recalculate_lane

if TYPE_CHECKING:
    from app.services.evaluations import ScoreInput


def check_in_slot(
    db: Session,
    *,
    session_id: int,
    slot_id: int,
    student: User,
    now: datetime,
) -> Slot:
    session = get_session(db, session_id)
    if session.status != SessionStatus.ACTIVE.value:
        raise session_not_active()

    initial = db.scalar(
        select(Slot).where(
            Slot.id == slot_id,
            Slot.session_id == session.id,
            Slot.student_id == student.id,
        )
    )
    if initial is None:
        raise slot_not_found()

    slots = lock_lane_slots(db, initial.lane_id)
    lane = db.get(Lane, initial.lane_id)
    assert lane is not None
    sweep_lane_no_shows(
        db, session=session, lane=lane, slots=slots, now=now
    )
    target = next((slot for slot in slots if slot.id == slot_id), None)
    if target is None or target.student_id != student.id:
        raise slot_not_found()
    if target.status != SlotStatus.WAITING.value:
        raise slot_not_waiting()

    target.status = SlotStatus.CHECKED_IN.value
    target.check_in_time = now
    target.updated_at = now
    record_queue_event(
        db,
        session_id=session.id,
        lane_id=target.lane_id,
        slot_id=target.id,
        event_type=QueueEventType.CHECK_IN,
        actor_id=student.id,
        now=now,
    )
    recalculate_lane(
        db, session=session, lane=lane, slots=slots, now=now
    )
    db.commit()
    db.refresh(target)
    return target


def start_slot(
    db: Session,
    *,
    session_id: int,
    slot_id: int,
    actor: User,
    now: datetime,
) -> Slot:
    session, lane, slot = resolve_staff_slot_context(
        db, session_id=session_id, slot_id=slot_id, user=actor
    )
    if session.status != SessionStatus.ACTIVE.value:
        raise session_not_active()

    from app.services.live_breaks import lock_lane

    lock_lane(db, lane.id)
    slots = lock_lane_slots(db, lane.id)
    sweep_lane_no_shows(
        db, session=session, lane=lane, slots=slots, now=now
    )
    target = next((item for item in slots if item.id == slot.id), None)
    if target is None:
        raise slot_not_found()

    in_progress = next(
        (
            item
            for item in slots
            if item.status == SlotStatus.IN_PROGRESS.value
        ),
        None,
    )
    if in_progress is not None:
        raise slot_in_progress(in_progress.id)
    if target.status != SlotStatus.CHECKED_IN.value:
        raise slot_not_checked_in()

    next_unresolved = next(
        (
            item
            for item in slots
            if item.status in UNRESOLVED_SLOT_STATUS_VALUES
        ),
        None,
    )
    if next_unresolved is None or next_unresolved.id != target.id:
        blocking_id = (
            next_unresolved.id if next_unresolved is not None else target.id
        )
        raise slot_not_next(blocking_id)

    break_end = get_active_break_end(
        lane, slots=slots, session=session, now=now
    )
    if break_end is not None and break_end > now:
        raise lane_on_break(break_end)

    target.status = SlotStatus.IN_PROGRESS.value
    target.actual_start = now
    target.updated_at = now
    record_queue_event(
        db,
        session_id=session.id,
        lane_id=lane.id,
        slot_id=target.id,
        event_type=QueueEventType.START,
        actor_id=actor.id,
        now=now,
    )
    recalculate_lane(
        db, session=session, lane=lane, slots=slots, now=now
    )
    db.commit()
    db.refresh(target)
    return target


def complete_slot(
    db: Session,
    *,
    session_id: int,
    slot_id: int,
    actor: User,
    now: datetime,
    score_inputs: list[ScoreInput] | None = None,
    feedback_notes: str | None = None,
    feedback_provided: bool = False,
) -> Slot:
    from app.services.evaluations import finalize_evaluation_for_completion
    from app.services.live_breaks import lock_lane

    session, lane, slot = resolve_staff_slot_context(
        db, session_id=session_id, slot_id=slot_id, user=actor
    )
    if session.status != SessionStatus.ACTIVE.value:
        raise session_not_active()

    lock_lane(db, lane.id)
    slots = lock_lane_slots(db, lane.id)
    sweep_lane_no_shows(
        db, session=session, lane=lane, slots=slots, now=now
    )
    target = next((item for item in slots if item.id == slot.id), None)
    if target is None:
        raise slot_not_found()
    if target.status != SlotStatus.IN_PROGRESS.value:
        raise slot_not_in_progress()

    finalize_evaluation_for_completion(
        db,
        session=session,
        slot=target,
        actor=actor,
        now=now,
        criterion_scores=score_inputs,
        feedback_notes=feedback_notes,
        feedback_provided=feedback_provided,
    )
    target.status = SlotStatus.COMPLETED.value
    target.actual_end = now
    target.updated_at = now
    record_queue_event(
        db,
        session_id=session.id,
        lane_id=lane.id,
        slot_id=target.id,
        event_type=QueueEventType.COMPLETE,
        actor_id=actor.id,
        now=now,
    )
    activate_pending_live_break(
        db, session=session, lane=lane, now=now
    )
    recalculate_lane(
        db, session=session, lane=lane, slots=slots, now=now
    )
    db.commit()
    db.refresh(target)
    return target
