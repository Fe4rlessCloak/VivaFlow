"""Lazy No-show sweep and Re-queue planning for active Lanes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.models.queue import QueueEventType
from app.models.session import (
    EvaluationSession,
    Lane,
    SessionStatus,
    Slot,
    SlotStatus,
)
from app.services.live_breaks import get_effective_break_end
from app.services.queue_engine import LaneProjection, ProjectionSlot, project_lane
from app.services.queue_events import record_queue_event


@dataclass
class RequeuePlan:
    ordered: list[Slot]
    new_floor: datetime
    projected_finish: datetime | None
    delta_minutes: int
    fit: bool


def project_lane_with_breaks(
    *,
    session: EvaluationSession,
    lane: Lane,
    projection_slots: list[ProjectionSlot],
    slots: list[Slot],
    now: datetime,
) -> LaneProjection:
    """Project Slots with every active/pending/scheduled Break effect."""
    return project_lane(
        projection_slots,
        now=now,
        slot_duration_mins=session.slot_duration_mins,
        active_break_end=get_effective_break_end(
            lane, slots=slots, session=session, now=now
        ),
    )


def check_projected_fit(
    *,
    session: EvaluationSession,
    lane: Lane,
    projection_slots: list[ProjectionSlot],
    slots: list[Slot],
    target_slot_id: int,
    now: datetime,
) -> tuple[datetime | None, bool]:
    """Return ``(projected_finish, fits_before_end)`` for a Slot change."""
    projection = project_lane_with_breaks(
        session=session,
        lane=lane,
        projection_slots=projection_slots,
        slots=slots,
        now=now,
    )
    finish = projection.projected_finishes.get(target_slot_id)
    return finish, finish is not None and finish <= session.end_time


def effective_floor(slot: Slot) -> datetime:
    return slot.booked_floor_start or slot.scheduled_start


def grid_starts(slots: list[Slot]) -> list[datetime]:
    return [
        slot.scheduled_start
        for slot in sorted(slots, key=lambda item: item.slot_number)
    ]


def plan_requeue(
    *,
    session: EvaluationSession,
    lane: Lane,
    slots: list[Slot],
    slot: Slot,
    now: datetime,
) -> RequeuePlan:
    ordered = sorted(slots, key=lambda item: (item.queue_position, item.id))
    idx = next(
        index for index, item in enumerate(ordered) if item.id == slot.id
    )
    target_idx = min(idx + session.requeue_window, len(ordered) - 1)
    candidate_order = list(ordered)
    candidate_order.pop(idx)
    candidate_order.insert(target_idx, slot)
    grid = grid_starts(slots)
    new_floor = grid[min(target_idx, len(grid) - 1)]
    old_floor = effective_floor(slot)
    delta_seconds = (new_floor - old_floor).total_seconds()
    delta_minutes = int(delta_seconds // 60)

    projection_slots: list[ProjectionSlot] = []
    for position, item in enumerate(candidate_order, start=1):
        floor = effective_floor(item)
        if item.id == slot.id:
            floor = new_floor
        projection_slots.append(
            ProjectionSlot(
                id=item.id,
                queue_position=position,
                scheduled_start=item.scheduled_start,
                status=SlotStatus(item.status),
                actual_start=item.actual_start,
                actual_end=item.actual_end,
                booked_floor_start=floor,
            )
        )
    finish, fit = check_projected_fit(
        session=session,
        lane=lane,
        projection_slots=projection_slots,
        slots=candidate_order,
        target_slot_id=slot.id,
        now=now,
    )
    return RequeuePlan(
        ordered=candidate_order,
        new_floor=new_floor,
        projected_finish=finish,
        delta_minutes=delta_minutes,
        fit=fit,
    )


def apply_requeue(
    slots: list[Slot],
    slot: Slot,
    plan: RequeuePlan,
    *,
    now: datetime,
) -> None:
    for position, item in enumerate(plan.ordered, start=1):
        if item.queue_position != position:
            item.queue_position = position
            item.updated_at = now
    slot.booked_floor_start = plan.new_floor
    slot.requeue_count += 1
    slot.updated_at = now
    slots[:] = plan.ordered


def sweep_lane_no_shows(
    db: Session,
    *,
    session: EvaluationSession,
    lane: Lane,
    slots: list[Slot],
    now: datetime,
) -> bool:
    """Lazily resolve overdue waiting Slots for an active Evaluation Session (ADR-0003)."""
    if session.status != SessionStatus.ACTIVE.value:
        return False
    grace = timedelta(minutes=session.grace_minutes)
    ordered = sorted(slots, key=lambda item: (item.queue_position, item.id))
    candidates = [
        slot
        for slot in ordered
        if slot.status == SlotStatus.WAITING.value
        and slot.check_in_time is None
        and now > effective_floor(slot) + grace
    ]
    changed = False
    for slot in candidates:
        if slot.status != SlotStatus.WAITING.value:
            continue
        if slot.requeue_count == 0:
            plan = plan_requeue(
                session=session,
                lane=lane,
                slots=slots,
                slot=slot,
                now=now,
            )
            if plan.fit:
                apply_requeue(slots, slot, plan, now=now)
                record_queue_event(
                    db,
                    session_id=session.id,
                    lane_id=lane.id,
                    slot_id=slot.id,
                    event_type=QueueEventType.REQUEUE,
                    actor_id=None,
                    now=now,
                    delta_minutes=plan.delta_minutes,
                )
                changed = True
                continue
        slot.status = SlotStatus.NO_SHOW.value
        slot.updated_at = now
        record_queue_event(
            db,
            session_id=session.id,
            lane_id=lane.id,
            slot_id=slot.id,
            event_type=QueueEventType.NO_SHOW_AUTO,
            actor_id=None,
            now=now,
        )
        changed = True
    if changed:
        slots[:] = sorted(
            slots, key=lambda item: (item.queue_position, item.id)
        )
    return changed
