"""Pure Hybrid Ripple ETA projection for one Lane (ADR-0001).

The engine is deterministic and side-effect free: callers pass an ordered
snapshot of a Lane's Slots plus the current time and optional live Break
interval, and receive computed Estimated Starts / projected finishes.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from app.models.session import SlotStatus


@dataclass(frozen=True)
class ProjectionSlot:
    id: int
    queue_position: int
    scheduled_start: datetime
    status: str
    actual_start: datetime | None = None
    actual_end: datetime | None = None


@dataclass(frozen=True)
class LaneProjection:
    estimated_starts: dict[int, datetime | None]
    projected_finishes: dict[int, datetime | None]
    next_unresolved_slot_id: int | None
    in_progress_slot_id: int | None
    in_progress_projected_end: datetime | None


def _latest(*values: datetime | None) -> datetime | None:
    present = [value for value in values if value is not None]
    if not present:
        return None
    return max(present)


_UNRESOLVED_STATUSES = {
    SlotStatus.WAITING.value,
    SlotStatus.CHECKED_IN.value,
    SlotStatus.IN_PROGRESS.value,
}


def project_lane(
    slots: list[ProjectionSlot] | tuple[ProjectionSlot, ...],
    *,
    now: datetime,
    slot_duration_mins: int,
    active_break_end: datetime | None = None,
) -> LaneProjection:
    """Project a Lane's ESTs according to the Hybrid Ripple rules.

    - Slots are processed by ``queue_position`` (stable ties by id).
    - Completed vivas finish at their actual end.
    - An in-progress viva projects finish at
      ``max(now, actual_start + slot_duration_mins)``.
    - A waiting/not-checked-in Slot starts at
      ``max(scheduled_start, now, previous projected finish, active break end)``.
    - A checked-in Slot starts at
      ``max(now, previous projected finish, active break end)`` and may be
      pulled earlier than its booked time.
    - Open unbooked Slots and terminal no-show Slots do not consume queue
      time. Scheduled Breaks are already baked into ``scheduled_start``.
    """
    if slot_duration_mins <= 0:
        raise ValueError("slot_duration_mins must be positive.")
    duration = timedelta(minutes=slot_duration_mins)

    ordered = sorted(slots, key=lambda slot: (slot.queue_position, slot.id))
    estimated_starts: dict[int, datetime | None] = {}
    projected_finishes: dict[int, datetime | None] = {}
    cursor: datetime | None = None
    next_unresolved_slot_id: int | None = None
    in_progress_slot_id: int | None = None
    in_progress_projected_end: datetime | None = None

    for slot in ordered:
        status = slot.status
        eta: datetime | None = None
        finish: datetime | None = None

        if status == SlotStatus.OPEN.value:
            eta = slot.scheduled_start
        elif status == SlotStatus.NO_SHOW.value:
            eta = None
        elif status == SlotStatus.COMPLETED.value:
            eta = slot.actual_start or slot.scheduled_start
            if slot.actual_end is not None:
                finish = slot.actual_end
            elif slot.actual_start is not None:
                finish = slot.actual_start + duration
            else:
                finish = slot.scheduled_start + duration
            cursor = _latest(cursor, finish)
        elif status == SlotStatus.IN_PROGRESS.value:
            if next_unresolved_slot_id is None:
                next_unresolved_slot_id = slot.id
            effective_start = slot.actual_start or slot.scheduled_start
            eta = effective_start
            finish = _latest(now, effective_start + duration)
            cursor = _latest(cursor, finish)
            if in_progress_slot_id is None:
                in_progress_slot_id = slot.id
                in_progress_projected_end = finish
        elif status == SlotStatus.WAITING.value:
            if next_unresolved_slot_id is None:
                next_unresolved_slot_id = slot.id
            eta = _latest(
                slot.scheduled_start,
                now,
                cursor,
                active_break_end,
            )
            assert eta is not None
            finish = eta + duration
            cursor = finish
        elif status == SlotStatus.CHECKED_IN.value:
            if next_unresolved_slot_id is None:
                next_unresolved_slot_id = slot.id
            eta = _latest(now, cursor, active_break_end)
            assert eta is not None
            finish = eta + duration
            cursor = finish
        else:
            raise ValueError(f"Unknown Slot status: {status}")

        estimated_starts[slot.id] = eta
        projected_finishes[slot.id] = finish

    return LaneProjection(
        estimated_starts=estimated_starts,
        projected_finishes=projected_finishes,
        next_unresolved_slot_id=next_unresolved_slot_id,
        in_progress_slot_id=in_progress_slot_id,
        in_progress_projected_end=in_progress_projected_end,
    )


__all__ = [
    "LaneProjection",
    "ProjectionSlot",
    "project_lane",
    "_UNRESOLVED_STATUSES",
]
