"""Append-only Queue Event recording and read helpers."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.queue import QueueEvent, QueueEventType
from app.services.access import resolve_staff_lane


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


def list_queue_events(
    db: Session,
    *,
    session_id: int,
    lane_id: int,
    user,
    now: datetime,
    limit: int = 100,
    offset: int = 0,
) -> list[QueueEvent]:
    from app.models.session import SessionStatus
    from app.services.no_show_sweep import sweep_lane_no_shows
    from app.services.queue_projection import lock_lane_slots, recalculate_lane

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
