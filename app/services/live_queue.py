from datetime import datetime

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

    slot = db.scalar(
        select(Slot)
        .where(
            Slot.id == slot_id,
            Slot.session_id == session.id,
            Slot.student_id == student.id,
        )
        .with_for_update()
    )
    if slot is None:
        raise slot_not_found()
    if slot.status != SlotStatus.WAITING.value:
        raise slot_not_waiting()

    slot.status = SlotStatus.CHECKED_IN.value
    slot.check_in_time = now
    slot.updated_at = now
    record_queue_event(
        db,
        session_id=session.id,
        lane_id=slot.lane_id,
        slot_id=slot.id,
        event_type=QueueEventType.CHECK_IN,
        actor_id=student.id,
        now=now,
    )
    db.commit()
    db.refresh(slot)
    return slot


def list_queue_events(
    db: Session,
    *,
    session_id: int,
    lane_id: int,
    user: User,
    limit: int = 100,
    offset: int = 0,
) -> list[QueueEvent]:
    session, lane = resolve_staff_lane(
        db, session_id=session_id, lane_id=lane_id, user=user
    )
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
