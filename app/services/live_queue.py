from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.queue import QueueEvent, QueueEventType
from app.models.session import (
    EvaluationSession,
    Lane,
    SessionStatus,
    Slot,
    SlotStatus,
)
from app.models.user import Role, User
from app.services.queue_engine import (
    LaneProjection,
    ProjectionSlot,
    project_lane,
)

if TYPE_CHECKING:
    from app.services.evaluations import ScoreInput

UNRESOLVED_SLOT_STATUSES = (
    SlotStatus.WAITING.value,
    SlotStatus.CHECKED_IN.value,
    SlotStatus.IN_PROGRESS.value,
)
TERMINAL_SLOT_STATUSES = (
    SlotStatus.COMPLETED.value,
    SlotStatus.NO_SHOW.value,
)


def session_not_found() -> AppError:
    return AppError(404, "session_not_found", "Evaluation session not found.")


def lane_not_found() -> AppError:
    return AppError(404, "lane_not_found", "Lane not found.")


def slot_not_found() -> AppError:
    return AppError(404, "slot_not_found", "Slot not found.")


def session_not_active() -> AppError:
    return AppError(
        409,
        "session_not_active",
        "Evaluation Session is not active.",
    )


def slot_not_waiting() -> AppError:
    return AppError(
        409,
        "slot_not_waiting",
        "Slot is not waiting for Check-in.",
    )


def booking_not_found() -> AppError:
    return AppError(
        404,
        "booking_not_found",
        "No Slot booked in this Evaluation Session.",
    )


def slot_not_checked_in() -> AppError:
    return AppError(
        409,
        "slot_not_checked_in",
        "The Slot's student is not checked in.",
    )


def slot_not_next(blocking_slot_id: int) -> AppError:
    return AppError(
        409,
        "slot_not_next",
        "Slot is not the next unresolved Slot in the Lane queue.",
        details={"blocking_slot_id": blocking_slot_id},
    )


def viva_in_progress(blocking_slot_id: int) -> AppError:
    return AppError(
        409,
        "viva_in_progress",
        "A viva is already in progress in this Lane.",
        details={"slot_id": blocking_slot_id},
    )


def slot_not_in_progress() -> AppError:
    return AppError(
        409,
        "slot_not_in_progress",
        "Slot does not have a viva in progress.",
    )


def lane_on_break(break_ends_at: datetime) -> AppError:
    return AppError(
        409,
        "lane_on_break",
        "Lane is on a live Break and cannot start a viva yet.",
        details={"break_ends_at": break_ends_at.isoformat()},
    )


@dataclass
class LaneQueueSnapshot:
    session: EvaluationSession
    lane: Lane
    slots: list[Slot]
    projection: LaneProjection
    now: datetime
    on_break: bool
    break_ends_at: datetime | None


@dataclass
class StudentLiveSnapshot:
    session: EvaluationSession
    lane: Lane
    slot: Slot
    position: int | None
    estimated_start: datetime | None
    viva_in_progress: bool
    current_projected_end: datetime | None
    on_break: bool
    break_ends_at: datetime | None


def record_queue_event(
    db: Session,
    *,
    session_id: int,
    lane_id: int,
    slot_id: int | None,
    event_type: QueueEventType | str,
    actor_id: int | None,
    now: datetime,
    delta_minutes: int | None = None,
    reason: str | None = None,
) -> QueueEvent:
    event = QueueEvent(
        session_id=session_id,
        lane_id=lane_id,
        slot_id=slot_id,
        event_type=QueueEventType(event_type).value,
        actor_id=actor_id,
        delta_minutes=delta_minutes,
        reason=reason,
        created_at=now,
    )
    db.add(event)
    return event


def resolve_staff_lane(
    db: Session,
    *,
    session_id: int,
    lane_id: int,
    user: User,
) -> tuple[EvaluationSession, Lane]:
    """Return the Session and Lane when the staff user may access that Lane.

    Owning instructors may access any Lane in their Session. TAs may access
    only the Lane assigned to them. Unowned resources look nonexistent.
    """
    session = db.get(EvaluationSession, session_id)
    if session is None:
        raise session_not_found()
    role = Role(user.role)
    if role == Role.INSTRUCTOR:
        if session.instructor_id != user.id:
            raise session_not_found()
        lane = db.scalar(
            select(Lane).where(
                Lane.id == lane_id,
                Lane.session_id == session.id,
            )
        )
        if lane is None:
            raise lane_not_found()
        return session, lane
    if role == Role.TA:
        lane = db.scalar(
            select(Lane).where(
                Lane.id == lane_id,
                Lane.session_id == session.id,
                Lane.ta_id == user.id,
            )
        )
        if lane is None:
            raise lane_not_found()
        return session, lane
    raise AppError(403, "forbidden", "Staff access is required.")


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


def get_active_live_break_end(lane: Lane, now: datetime) -> datetime | None:
    """Return the end of an active live Break blocking the Lane, if any.

    Ticket #8 persists live LaneBreak rows and will implement this lookup.
    Until then no live Break interval exists.
    """
    return None


def lane_break_status(lane: Lane, now: datetime) -> tuple[bool, datetime | None]:
    break_end = get_active_live_break_end(lane, now)
    if break_end is not None and break_end > now:
        return True, break_end
    return False, None


def _projection_slot(slot: Slot) -> ProjectionSlot:
    return ProjectionSlot(
        id=slot.id,
        queue_position=slot.queue_position,
        scheduled_start=slot.scheduled_start,
        status=slot.status,
        actual_start=slot.actual_start,
        actual_end=slot.actual_end,
        booked_floor_start=slot.booked_floor_start,
    )


@dataclass
class RequeuePlan:
    ordered: list[Slot]
    new_floor: datetime
    projected_finish: datetime | None
    delta_minutes: int
    fit: bool


def _effective_floor(slot: Slot) -> datetime:
    return slot.booked_floor_start or slot.scheduled_start


def _grid_starts(slots: list[Slot]) -> list[datetime]:
    return [
        slot.scheduled_start
        for slot in sorted(slots, key=lambda item: item.slot_number)
    ]


def _plan_requeue(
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
    grid_starts = _grid_starts(slots)
    new_floor = grid_starts[min(target_idx, len(grid_starts) - 1)]
    old_floor = _effective_floor(slot)
    delta_seconds = (new_floor - old_floor).total_seconds()
    delta_minutes = int(delta_seconds // 60)

    projection_slots: list[ProjectionSlot] = []
    for position, item in enumerate(candidate_order, start=1):
        floor = _effective_floor(item)
        if item.id == slot.id:
            floor = new_floor
        projection_slots.append(
            ProjectionSlot(
                id=item.id,
                queue_position=position,
                scheduled_start=item.scheduled_start,
                status=item.status,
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
    finish = projection.projected_finishes.get(slot.id)
    fit = finish is not None and finish <= session.end_time
    return RequeuePlan(
        ordered=candidate_order,
        new_floor=new_floor,
        projected_finish=finish,
        delta_minutes=delta_minutes,
        fit=fit,
    )


def _apply_requeue(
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
    """Lazily resolve overdue waiting Slots for an active Session (ADR-0003)."""
    if session.status != SessionStatus.ACTIVE.value:
        return False
    grace = timedelta(minutes=session.grace_minutes)
    ordered = sorted(slots, key=lambda item: (item.queue_position, item.id))
    candidates = [
        slot
        for slot in ordered
        if slot.status == SlotStatus.WAITING.value
        and slot.check_in_time is None
        and now > _effective_floor(slot) + grace
    ]
    changed = False
    for slot in candidates:
        if slot.status != SlotStatus.WAITING.value:
            continue
        if slot.requeue_count == 0:
            plan = _plan_requeue(
                session=session,
                lane=lane,
                slots=slots,
                slot=slot,
                now=now,
            )
            if plan.fit:
                _apply_requeue(slots, slot, plan, now=now)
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


def recalculate_lane(
    db: Session,
    *,
    session: EvaluationSession,
    lane: Lane,
    slots: list[Slot],
    now: datetime,
) -> LaneProjection:
    break_end = get_active_live_break_end(lane, now)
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


def check_in_slot(
    db: Session,
    *,
    session_id: int,
    slot_id: int,
    student: User,
    now: datetime,
) -> Slot:
    session = db.get(EvaluationSession, session_id)
    if session is None:
        raise session_not_found()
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
    slots = lock_lane_slots(db, lane.id)
    sweep_lane_no_shows(
        db, session=session, lane=lane, slots=slots, now=now
    )
    projection = recalculate_lane(
        db, session=session, lane=lane, slots=slots, now=now
    )
    on_break, break_ends_at = lane_break_status(lane, now)
    db.commit()
    return LaneQueueSnapshot(
        session=session,
        lane=lane,
        slots=slots,
        projection=projection,
        now=now,
        on_break=on_break,
        break_ends_at=break_ends_at,
    )


def get_student_live_view(
    db: Session,
    *,
    session_id: int,
    student: User,
    now: datetime,
) -> StudentLiveSnapshot:
    session = db.get(EvaluationSession, session_id)
    if session is None:
        raise session_not_found()

    initial = db.scalar(
        select(Slot).where(
            Slot.session_id == session.id,
            Slot.student_id == student.id,
        )
    )
    if initial is None:
        raise booking_not_found()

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
        raise booking_not_found()
    target = slots[target_index]
    projection = recalculate_lane(
        db, session=session, lane=lane, slots=slots, now=now
    )
    on_break, break_ends_at = lane_break_status(lane, now)

    if target.status in TERMINAL_SLOT_STATUSES:
        position: int | None = None
    else:
        ahead = sum(
            1
            for slot in slots[:target_index]
            if slot.status in UNRESOLVED_SLOT_STATUSES
        )
        position = ahead + 1

    estimated_start = projection.estimated_starts[target.id]
    viva_in_progress = projection.in_progress_slot_id is not None
    current_projected_end = projection.in_progress_projected_end
    db.commit()
    return StudentLiveSnapshot(
        session=session,
        lane=lane,
        slot=target,
        position=position,
        estimated_start=estimated_start,
        viva_in_progress=viva_in_progress,
        current_projected_end=current_projected_end,
        on_break=on_break,
        break_ends_at=break_ends_at,
    )


def resolve_staff_slot_context(
    db: Session,
    *,
    session_id: int,
    slot_id: int,
    user: User,
) -> tuple[EvaluationSession, Lane, Slot]:
    session = db.get(EvaluationSession, session_id)
    if session is None:
        raise session_not_found()
    role = Role(user.role)
    if role == Role.INSTRUCTOR:
        if session.instructor_id != user.id:
            raise session_not_found()
        slot = db.scalar(
            select(Slot).where(
                Slot.id == slot_id,
                Slot.session_id == session.id,
            )
        )
        if slot is None:
            raise slot_not_found()
        lane = db.get(Lane, slot.lane_id)
        if lane is None or lane.session_id != session.id:
            raise lane_not_found()
        return session, lane, slot
    if role == Role.TA:
        assigned_lane = db.scalar(
            select(Lane).where(
                Lane.session_id == session.id,
                Lane.ta_id == user.id,
            )
        )
        if assigned_lane is None:
            raise session_not_found()
        slot = db.scalar(
            select(Slot).where(
                Slot.id == slot_id,
                Slot.session_id == session.id,
            )
        )
        if slot is None:
            raise slot_not_found()
        lane = db.get(Lane, slot.lane_id)
        if lane is None or lane.ta_id != user.id:
            raise lane_not_found()
        return session, lane, slot
    raise AppError(403, "forbidden", "Staff access is required.")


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
        raise viva_in_progress(in_progress.id)
    if target.status != SlotStatus.CHECKED_IN.value:
        raise slot_not_checked_in()

    next_unresolved = next(
        (
            item
            for item in slots
            if item.status in UNRESOLVED_SLOT_STATUSES
        ),
        None,
    )
    if next_unresolved is None or next_unresolved.id != target.id:
        blocking_id = (
            next_unresolved.id if next_unresolved is not None else target.id
        )
        raise slot_not_next(blocking_id)

    break_end = get_active_live_break_end(lane, now)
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
    recalculate_lane(
        db, session=session, lane=lane, slots=slots, now=now
    )
    db.commit()
    db.refresh(target)
    return target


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
    if target.status != SlotStatus.WAITING.value:
        raise AppError(
            409,
            "slot_not_waiting",
            "Only a waiting Slot can be marked No-show.",
        )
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
    plan = _plan_requeue(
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
    _apply_requeue(slots, target, plan, now=now)
    record_queue_event(
        db,
        session_id=session.id,
        lane_id=lane.id,
        slot_id=target.id,
        event_type=QueueEventType.MANUAL_OVERRIDE,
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
    old_floor = _effective_floor(target)
    new_floor = max(old_floor, now)
    projection_slots: list[ProjectionSlot] = []
    for item in sorted(slots, key=lambda slot: (slot.queue_position, slot.id)):
        status = item.status
        floor = _effective_floor(item)
        if item.id == target.id:
            status = SlotStatus.WAITING.value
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


def list_queue_events(
    db: Session,
    *,
    session_id: int,
    lane_id: int,
    user: User,
    now: datetime,
    limit: int = 100,
    offset: int = 0,
) -> list[QueueEvent]:
    session, lane = resolve_staff_lane(
        db, session_id=session_id, lane_id=lane_id, user=user
    )
    if session.status == SessionStatus.ACTIVE.value:
        slots = lock_lane_slots(db, lane.id)
        sweep_lane_no_shows(
            db, session=session, lane=lane, slots=slots, now=now
        )
        recalculate_lane(
            db, session=session, lane=lane, slots=slots, now=now
        )
        db.commit()
    return list(
        db.scalars(
            select(QueueEvent)
            .where(
                QueueEvent.session_id == session.id,
                QueueEvent.lane_id == lane.id,
            )
            .order_by(QueueEvent.id)
            .offset(offset)
            .limit(limit)
        ).all()
    )
