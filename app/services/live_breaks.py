"""Live Break state, lifecycle mutations, and view helpers for a Lane."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.queue import QueueEventType
from app.models.session import (
    BreakType,
    EvaluationSession,
    Lane,
    LaneBreak,
    LiveBreakStatus,
    SlotStatus,
)
from app.models.user import User
from app.services.access import ensure_session_active, resolve_staff_lane
from app.services.queue_events import record_queue_event


@dataclass(frozen=True)
class BreakViewState:
    on_break: bool
    break_ends_at: datetime | None
    break_status: str | None
    pending_break_ends_at: datetime | None


def lane_on_break(break_ends_at: datetime) -> AppError:
    return AppError(
        409,
        "lane_on_break",
        "Lane is on a Break and cannot start a Slot yet.",
        details={"break_ends_at": break_ends_at.isoformat()},
    )


def live_break_not_found() -> AppError:
    return AppError(404, "live_break_not_found", "Live Break not found.")


def live_break_already_exists(
    *,
    break_id: int | None = None,
    status: str | None = None,
    break_ends_at: datetime | None = None,
) -> AppError:
    details: dict[str, object] = {}
    if break_id is not None:
        details["break_id"] = break_id
    if status is not None:
        details["status"] = status
    if break_ends_at is not None:
        details["break_ends_at"] = break_ends_at.isoformat()
    return AppError(
        409,
        "live_break_already_exists",
        "Lane already has a live Break pending or in progress.",
        details=details or None,
    )


def live_break_closed(status: str) -> AppError:
    return AppError(
        409,
        "live_break_closed",
        "Live Break has already ended or been cancelled.",
        details={"status": status},
    )


def _live_breaks(lane: Lane) -> list[LaneBreak]:
    return [
        lane_break
        for lane_break in lane.breaks
        if lane_break.break_type == BreakType.LIVE.value
    ]


def _pending_live_break(lane: Lane) -> LaneBreak | None:
    return next(
        (
            lane_break
            for lane_break in _live_breaks(lane)
            if lane_break.status == LiveBreakStatus.PENDING.value
        ),
        None,
    )


def expire_finished_live_breaks(
    db: Session,
    *,
    session: EvaluationSession,
    lane: Lane,
    now: datetime,
) -> None:
    """Lazily close active live Breaks whose planned end has passed.

    A naturally expired Break records exactly one system ``live_break_end``
    Queue Event timestamped at the Break's planned end, so repeated lazy reads
    never duplicate the event.
    """
    for lane_break in _live_breaks(lane):
        if (
            lane_break.status == LiveBreakStatus.ACTIVE.value
            and lane_break.ends_at is not None
            and lane_break.ends_at <= now
        ):
            lane_break.status = LiveBreakStatus.ENDED.value
            lane_break.updated_at = now
            record_queue_event(
                db,
                session_id=session.id,
                lane_id=lane.id,
                slot_id=None,
                event_type=QueueEventType.LIVE_BREAK_END,
                actor_id=None,
                now=lane_break.ends_at,
                delta_minutes=lane_break.duration_mins,
                reason=lane_break.note,
            )


def get_active_live_break_end(lane: Lane, now: datetime) -> datetime | None:
    """Return the end of an active live Break blocking the Lane, if any."""
    for lane_break in _live_breaks(lane):
        if (
            lane_break.status == LiveBreakStatus.ACTIVE.value
            and lane_break.ends_at is not None
            and lane_break.ends_at > now
        ):
            return lane_break.ends_at
    return None


def lane_break_status(lane: Lane, now: datetime) -> tuple[bool, datetime | None]:
    break_end = get_active_live_break_end(lane, now)
    if break_end is not None and break_end > now:
        return True, break_end
    return False, None


def scheduled_break_intervals(
    lane: Lane,
    *,
    slots: list,
    slot_duration_mins: int,
) -> list[tuple[datetime, datetime]]:
    """Return scheduled Break intervals for a Lane deterministically.

    Clock-window Breaks use their configured ``starts_at``/``ends_at``.
    After-slot Breaks begin after the Kth Slot's `scheduled_start` plus
    `slot_duration_mins` and last for `duration_mins`.
    """
    slots_by_number = {slot.slot_number: slot for slot in slots}
    intervals: list[tuple[datetime, datetime]] = []
    for lane_break in lane.breaks:
        if lane_break.break_type != BreakType.SCHEDULED.value:
            continue
        if (
            lane_break.starts_at is not None
            and lane_break.ends_at is not None
        ):
            intervals.append((lane_break.starts_at, lane_break.ends_at))
            continue
        if (
            lane_break.after_slot_number is not None
            and lane_break.duration_mins is not None
        ):
            after_slot = slots_by_number.get(lane_break.after_slot_number)
            if after_slot is None:
                continue
            starts_at = after_slot.scheduled_start + timedelta(
                minutes=slot_duration_mins
            )
            ends_at = starts_at + timedelta(minutes=lane_break.duration_mins)
            intervals.append((starts_at, ends_at))
    return intervals


def get_active_scheduled_break_end(
    lane: Lane,
    *,
    slots: list,
    slot_duration_mins: int,
    now: datetime,
) -> datetime | None:
    """Return the end of an active scheduled Break, if now is inside one."""
    active_ends = [
        ends_at
        for starts_at, ends_at in scheduled_break_intervals(
            lane, slots=slots, slot_duration_mins=slot_duration_mins
        )
        if starts_at <= now < ends_at
    ]
    return max(active_ends) if active_ends else None


def get_active_break_end(
    lane: Lane,
    *,
    slots: list,
    session: EvaluationSession,
    now: datetime,
) -> datetime | None:
    """Return the active live or scheduled Break end blocking new starts."""
    candidates = [
        value
        for value in (
            get_active_live_break_end(lane, now),
            get_active_scheduled_break_end(
                lane,
                slots=slots,
                slot_duration_mins=session.slot_duration_mins,
                now=now,
            ),
        )
        if value is not None and value > now
    ]
    return max(candidates) if candidates else None


def pending_live_break_end(
    lane: Lane,
    *,
    slots: list,
    now: datetime,
    slot_duration_mins: int,
) -> tuple[LaneBreak | None, datetime | None]:
    """Projected end of a pending live Break, if any."""
    pending = _pending_live_break(lane)
    if pending is None:
        return None, None
    in_progress = next(
        (
            slot
            for slot in slots
            if slot.status == SlotStatus.IN_PROGRESS.value
        ),
        None,
    )
    if in_progress is not None:
        effective_start = in_progress.actual_start or in_progress.scheduled_start
        slot_end = max(
            now, effective_start + timedelta(minutes=slot_duration_mins)
        )
    else:
        slot_end = now
    duration = timedelta(minutes=pending.duration_mins or 0)
    return pending, slot_end + duration


def get_effective_break_end(
    lane: Lane,
    *,
    slots: list,
    session: EvaluationSession,
    now: datetime,
) -> datetime | None:
    """Full Break end used by ETA projection and fit checks.

    Combines active live and scheduled Breaks with a pending live Break's
    projected end so requeue/reinstate projections match live views.
    """
    _, pending_end = pending_live_break_end(
        lane,
        slots=slots,
        now=now,
        slot_duration_mins=session.slot_duration_mins,
    )
    candidates = [
        value
        for value in (
            get_active_live_break_end(lane, now),
            get_active_scheduled_break_end(
                lane,
                slots=slots,
                slot_duration_mins=session.slot_duration_mins,
                now=now,
            ),
            pending_end,
        )
        if value is not None and value > now
    ]
    return max(candidates) if candidates else None


def lane_break_view_state(
    lane: Lane,
    *,
    slots: list,
    session: EvaluationSession,
    now: datetime,
) -> BreakViewState:
    """Read-only view of a Lane's active/pending live Break state."""
    active_end = get_active_live_break_end(lane, now)
    if active_end is not None and active_end > now:
        return BreakViewState(
            on_break=True,
            break_ends_at=active_end,
            break_status=LiveBreakStatus.ACTIVE.value,
            pending_break_ends_at=None,
        )
    pending, pending_end = pending_live_break_end(
        lane,
        slots=slots,
        now=now,
        slot_duration_mins=session.slot_duration_mins,
    )
    if pending is not None:
        return BreakViewState(
            on_break=False,
            break_ends_at=None,
            break_status=LiveBreakStatus.PENDING.value,
            pending_break_ends_at=pending_end,
        )
    return BreakViewState(
        on_break=False,
        break_ends_at=None,
        break_status=None,
        pending_break_ends_at=None,
    )


def lock_lane(db: Session, lane_id: int) -> None:
    db.execute(select(Lane.id).where(Lane.id == lane_id).with_for_update())


def refresh_lane_breaks(db: Session, lane: Lane) -> list[LaneBreak]:
    db.flush()
    db.expire(lane, ["breaks"])
    return list(lane.breaks)


def post_live_break(
    db: Session,
    *,
    session_id: int,
    lane_id: int,
    actor: User,
    now: datetime,
    duration_mins: int,
    note: str | None,
) -> LaneBreak:
    from app.services.no_show_sweep import sweep_lane_no_shows
    from app.services.queue_projection import lock_lane_slots, recalculate_lane

    session, lane = resolve_staff_lane(
        db, session_id=session_id, lane_id=lane_id, user=actor
    )
    ensure_session_active(session)

    lock_lane(db, lane.id)
    refresh_lane_breaks(db, lane)
    slots = lock_lane_slots(db, lane.id)
    sweep_lane_no_shows(
        db, session=session, lane=lane, slots=slots, now=now
    )
    expire_finished_live_breaks(db, session=session, lane=lane, now=now)
    db.flush()
    existing = next(
        (
            lane_break
            for lane_break in _live_breaks(lane)
            if lane_break.status
            in (
                LiveBreakStatus.PENDING.value,
                LiveBreakStatus.ACTIVE.value,
            )
        ),
        None,
    )
    if existing is not None:
        raise live_break_already_exists(
            break_id=existing.id,
            status=existing.status,
            break_ends_at=existing.ends_at,
        )

    in_progress = next(
        (
            slot
            for slot in slots
            if slot.status == SlotStatus.IN_PROGRESS.value
        ),
        None,
    )
    if in_progress is None:
        status = LiveBreakStatus.ACTIVE.value
        starts_at = now
        ends_at = now + timedelta(minutes=duration_mins)
    else:
        status = LiveBreakStatus.PENDING.value
        starts_at = None
        ends_at = None

    lane_break = LaneBreak(
        lane_id=lane.id,
        break_type=BreakType.LIVE.value,
        status=status,
        duration_mins=duration_mins,
        actor_id=actor.id,
        note=note,
        starts_at=starts_at,
        ends_at=ends_at,
        created_at=now,
        updated_at=now,
    )
    db.add(lane_break)
    if status == LiveBreakStatus.ACTIVE.value:
        record_queue_event(
            db,
            session_id=session.id,
            lane_id=lane.id,
            slot_id=None,
            event_type=QueueEventType.LIVE_BREAK_START,
            actor_id=actor.id,
            now=now,
            delta_minutes=duration_mins,
            reason=note,
        )
    try:
        refresh_lane_breaks(db, lane)
        recalculate_lane(
            db, session=session, lane=lane, slots=slots, now=now
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise live_break_already_exists() from exc
    db.refresh(lane_break)
    return lane_break


def _get_live_break_for_update(
    db: Session, *, lane: Lane, break_id: int
) -> LaneBreak:
    lane_break = db.scalar(
        select(LaneBreak)
        .where(
            LaneBreak.id == break_id,
            LaneBreak.lane_id == lane.id,
            LaneBreak.break_type == BreakType.LIVE.value,
        )
        .with_for_update()
    )
    if lane_break is None:
        raise live_break_not_found()
    return lane_break


def _close_live_break(
    db: Session,
    *,
    session_id: int,
    lane_id: int,
    break_id: int,
    actor: User,
    now: datetime,
    cancel: bool,
) -> LaneBreak:
    from app.services.no_show_sweep import sweep_lane_no_shows
    from app.services.queue_projection import lock_lane_slots, recalculate_lane

    session, lane = resolve_staff_lane(
        db, session_id=session_id, lane_id=lane_id, user=actor
    )
    ensure_session_active(session)

    lock_lane(db, lane.id)
    slots = lock_lane_slots(db, lane.id)
    sweep_lane_no_shows(
        db, session=session, lane=lane, slots=slots, now=now
    )
    lane_break = _get_live_break_for_update(db, lane=lane, break_id=break_id)
    if lane_break.status == LiveBreakStatus.PENDING.value:
        lane_break.status = LiveBreakStatus.CANCELLED.value
        lane_break.updated_at = now
        event_type = QueueEventType.LIVE_BREAK_CANCEL
    elif lane_break.status == LiveBreakStatus.ACTIVE.value:
        if lane_break.ends_at is not None and lane_break.ends_at <= now:
            raise live_break_closed(LiveBreakStatus.ENDED.value)
        starts_at = lane_break.starts_at or now
        if cancel:
            lane_break.status = LiveBreakStatus.CANCELLED.value
            event_type = QueueEventType.LIVE_BREAK_CANCEL
        else:
            lane_break.status = LiveBreakStatus.ENDED.value
            event_type = QueueEventType.LIVE_BREAK_END
        lane_break.ends_at = max(now, starts_at)
        lane_break.updated_at = now
    else:
        raise live_break_closed(lane_break.status or "")

    record_queue_event(
        db,
        session_id=session.id,
        lane_id=lane.id,
        slot_id=None,
        event_type=event_type,
        actor_id=actor.id,
        now=now,
        delta_minutes=lane_break.duration_mins,
        reason=lane_break.note,
    )
    refresh_lane_breaks(db, lane)
    recalculate_lane(db, session=session, lane=lane, slots=slots, now=now)
    db.commit()
    db.refresh(lane_break)
    return lane_break


def end_live_break(
    db: Session,
    *,
    session_id: int,
    lane_id: int,
    break_id: int,
    actor: User,
    now: datetime,
) -> LaneBreak:
    return _close_live_break(
        db,
        session_id=session_id,
        lane_id=lane_id,
        break_id=break_id,
        actor=actor,
        now=now,
        cancel=False,
    )


def cancel_live_break(
    db: Session,
    *,
    session_id: int,
    lane_id: int,
    break_id: int,
    actor: User,
    now: datetime,
) -> LaneBreak:
    return _close_live_break(
        db,
        session_id=session_id,
        lane_id=lane_id,
        break_id=break_id,
        actor=actor,
        now=now,
        cancel=True,
    )


def activate_pending_live_break(
    db: Session,
    *,
    session: EvaluationSession,
    lane: Lane,
    now: datetime,
) -> LaneBreak | None:
    """Start a pending live Break when the current Slot completes."""
    pending_break = db.scalar(
        select(LaneBreak)
        .where(
            LaneBreak.lane_id == lane.id,
            LaneBreak.break_type == BreakType.LIVE.value,
            LaneBreak.status == LiveBreakStatus.PENDING.value,
        )
        .with_for_update()
    )
    if pending_break is None:
        return None
    duration = timedelta(minutes=pending_break.duration_mins or 0)
    pending_break.status = LiveBreakStatus.ACTIVE.value
    pending_break.starts_at = now
    pending_break.ends_at = now + duration
    pending_break.updated_at = now
    record_queue_event(
        db,
        session_id=session.id,
        lane_id=lane.id,
        slot_id=None,
        event_type=QueueEventType.LIVE_BREAK_START,
        actor_id=pending_break.actor_id,
        now=now,
        delta_minutes=pending_break.duration_mins,
        reason=pending_break.note,
    )
    refresh_lane_breaks(db, lane)
    return pending_break
