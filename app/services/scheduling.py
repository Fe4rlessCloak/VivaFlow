from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass(frozen=True)
class BreakSpec:
    after_slot_number: int | None = None
    duration_mins: int | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None


def generate_lane_slots(
    *,
    window_start: datetime,
    window_end: datetime,
    slot_duration_mins: int,
    breaks: list[BreakSpec],
) -> list[tuple[int, datetime]]:
    """Walk a Lane's Evaluation Session window and return deterministic Slot starts.

    Slots have length ``slot_duration_mins`` and are numbered from 1.
    Clock-window Breaks never overlap a Slot: when the next Slot would
    overlap a Break window the cursor jumps to the Break's end. After-slot
    Breaks add a gap of ``duration_mins`` immediately after the Kth booked
    Slot. Time left over that cannot fit a full Slot is ignored.
    """
    if slot_duration_mins <= 0:
        raise ValueError("slot_duration_mins must be positive.")
    duration = timedelta(minutes=slot_duration_mins)
    after_slot_gaps: dict[int, timedelta] = defaultdict(timedelta)
    clock_windows: list[tuple[datetime, datetime]] = []

    for lane_break in breaks:
        if lane_break.after_slot_number is not None:
            if lane_break.duration_mins is None or lane_break.duration_mins < 1:
                raise ValueError(
                    "After-slot Breaks require a positive duration_mins."
                )
            after_slot_gaps[lane_break.after_slot_number] += timedelta(
                minutes=lane_break.duration_mins
            )
        elif lane_break.starts_at is not None and lane_break.ends_at is not None:
            if lane_break.ends_at <= lane_break.starts_at:
                raise ValueError("Break clock window must end after it starts.")
            clock_windows.append((lane_break.starts_at, lane_break.ends_at))
        else:
            raise ValueError("Invalid scheduled Break shape.")

    clock_windows.sort(key=lambda window: (window[0], window[1]))
    slots: list[tuple[int, datetime]] = []
    cursor = window_start
    slot_number = 1

    while True:
        while True:
            skipped = False
            for break_start, break_end in clock_windows:
                if cursor < break_end and cursor + duration > break_start:
                    cursor = break_end
                    skipped = True
                    break
            if not skipped:
                break

        if cursor + duration > window_end:
            break

        slots.append((slot_number, cursor))
        cursor += duration
        gap = after_slot_gaps.get(slot_number)
        if gap:
            cursor += gap
        slot_number += 1

    return slots
