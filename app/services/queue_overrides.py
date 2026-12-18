"""Manual staff queue overrides: mark No-show, Re-queue, reinstate."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.queue import QueueEventType
from app.models.session import (
    EvaluationSession,
    Lane,
    SessionStatus,
    Slot,
    SlotStatus,
)
from app.models.user import User
from app.services.access import (
    resolve_staff_slot_context,
    session_not_active,
    slot_not_found,
)
from app.services.live_breaks import get_active_live_break_end
from app.services.no_show_sweep import (
    apply_requeue,
    effective_floor,
    plan_requeue,
    sweep_lane_no_shows,
)
from app.services.queue_engine import ProjectionSlot, project_lane
from app.services.queue_errors import slot_not_markable_no_show
from app.services.queue_events import record_queue_event
from app.services.queue_projection import lock_lane_slots, recalculate_lane


def _resolve_override_context(
    db: Session,
    *,
    session_id: int,
    slot_id: int,
    actor: User,
    now: datetime,
) -> tuple[EvaluationSession, Lane, list[Slot], Slot]:
    session, lane, slot = resolve_staff_slot_context(
        db, session_id=session_id, slot_id=slot_id, user=actor
    )
    if session.status != SessionStatus.ACTIVE.value:
        raise session_not_active()
    slots = lock_lane_slots(db, lane.id)
    sweep_lane_no_shows(
        db, session=session, lane=lane, slots=slots, now=now
    )
    target = next((item for item in slots if item.id == slot.id), None)
    if target is None:
        raise slot_not_found()
    return session, lane, slots, target


def manual_mark_no_show(
    db: Session,
    *,
    session_id: int,
    slot_id: int,
    actor: User,
    reason: str,
    now: datetime,
) -> Slot:
    session, lane, slots, target = _resolve_override_context(
        db, session_id=session_id, slot_id=slot_id, actor=actor, now=now
    )
    if target.status not in (
        SlotStatus.WAITING.value,
        SlotStatus.CHECKED_IN.value,
    ):
        raise slot_not_markable_no_show()
    target.status = SlotStatus.NO_SHOW.value
    target.updated_at = now
    record_queue_event(
        db,
        session_id=session.id,
        lane_id=lane.id,
        slot_id=target.id,
        event_type=QueueEventType.NO_SHOW_MANUAL,
        actor_id=actor.id,
        reason=reason,
        now=now,
    )
    recalculate_lane(
        db, session=session, lane=lane, slots=slots, now=now
    )
    db.commit()
    db.refresh(target)
    return target


def manual_requeue_slot(
    db: Session,
    *,
    session_id: int,
    slot_id: int,
    actor: User,
    reason: str,
    now: datetime,
) -> Slot:
    session, lane, slots, target = _resolve_override_context(
        db, session_id=session_id, slot_id=slot_id, actor=actor, now=now
    )
    if target.status != SlotStatus.WAITING.value:
        raise AppError(
            409,
            "slot_not_waiting",
            "Only a waiting Slot can be re-queued.",
        )
    plan = plan_requeue(
        session=session,
        lane=lane,
        slots=slots,
        slot=target,
        now=now,
    )
    if not plan.fit:
        raise AppError(
            409,
            "requeue_no_fit",
            "Slot cannot be re-queued because its projected finish would "
            "exceed the Session end time.",
            details={
                "projected_finish": (
                    plan.projected_finish.isoformat()
                    if plan.projected_finish is not None
                    else None
                )
            },
        )
    apply_requeue(slots, target, plan, now=now)
    record_queue_event(
        db,
        session_id=session.id,
        lane_id=lane.id,
        slot_id=target.id,
        event_type=QueueEventType.REQUEUE,
        actor_id=actor.id,
        now=now,
        delta_minutes=plan.delta_minutes,
        reason=reason,
    )
    recalculate_lane(
        db, session=session, lane=lane, slots=slots, now=now
    )
    db.commit()
    db.refresh(target)
    return target


def manual_reinstate_slot(
    db: Session,
    *,
    session_id: int,
    slot_id: int,
    actor: User,
    reason: str,
    now: datetime,
) -> Slot:
    session, lane, slots, target = _resolve_override_context(
        db, session_id=session_id, slot_id=slot_id, actor=actor, now=now
    )
    if target.status != SlotStatus.NO_SHOW.value:
        raise AppError(
            409,
            "slot_not_no_show",
            "Only a terminal No-show Slot can be reinstated.",
        )
    old_floor = effective_floor(target)
    new_floor = max(old_floor, now)
    projection_slots: list[ProjectionSlot] = []
    for item in sorted(slots, key=lambda slot: (slot.queue_position, slot.id)):
        status = SlotStatus(item.status)
        floor = effective_floor(item)
        if item.id == target.id:
            status = SlotStatus.WAITING
            floor = new_floor
        projection_slots.append(
            ProjectionSlot(
                id=item.id,
                queue_position=item.queue_position,
                scheduled_start=item.scheduled_start,
                status=status,
                actual_start=item.actual_start,
                actual_end=item.actual_end,
                booked_floor_start=floor,
            )
        )
    projection = project_lane(
        projection_slots,
        now=now,
        slot_duration_mins=session.slot_duration_mins,
        active_break_end=get_active_live_break_end(lane, now),
    )
    finish = projection.projected_finishes.get(target.id)
    if finish is None or finish > session.end_time:
        raise AppError(
            409,
            "reinstate_no_fit",
            "Slot cannot be reinstated because its projected finish would "
            "exceed the Session end time.",
            details={
                "projected_finish": (
                    finish.isoformat() if finish is not None else None
                )
            },
        )
    target.status = SlotStatus.WAITING.value
    target.booked_floor_start = new_floor
    target.check_in_time = None
    target.updated_at = now
    record_queue_event(
        db,
        session_id=session.id,
        lane_id=lane.id,
        slot_id=target.id,
        event_type=QueueEventType.REINSTATE,
        actor_id=actor.id,
        reason=reason,
        now=now,
    )
    recalculate_lane(
        db, session=session, lane=lane, slots=slots, now=now
    )
    db.commit()
    db.refresh(target)
    return target
