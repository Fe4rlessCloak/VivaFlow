from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.session import Slot, SlotStatus
from app.models.user import Role, User
from app.services.access import (
    booking_not_found,
    ensure_session_open,
    get_owned_session,
    get_session,
    get_session_slot,
)


def slot_not_available() -> AppError:
    return AppError(409, "slot_not_available", "Slot is not open for booking.")


def already_booked() -> AppError:
    return AppError(
        409,
        "already_booked",
        "Student already holds a Slot in this Evaluation Session.",
    )


def _reset_slot(slot: Slot, now: datetime) -> None:
    slot.requeue_count = 0
    slot.check_in_time = None
    slot.submission_time = None
    slot.actual_start = None
    slot.actual_end = None
    slot.estimated_start = slot.scheduled_start
    slot.updated_at = now


def mark_slot_booked(slot: Slot, student_id: int, now: datetime) -> None:
    slot.student_id = student_id
    slot.status = SlotStatus.WAITING.value
    _reset_slot(slot, now)


def _mark_open(slot: Slot, now: datetime) -> None:
    slot.student_id = None
    slot.status = SlotStatus.OPEN.value
    _reset_slot(slot, now)


def is_session_student_conflict(exc: IntegrityError) -> bool:
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)
    return constraint_name == "uq_slots_session_student"


def book_slot(
    db: Session,
    *,
    session_id: int,
    slot_id: int,
    student: User,
    now: datetime,
) -> Slot:
    session = get_session(db, session_id)
    ensure_session_open(session)
    slot = get_session_slot(db, session.id, slot_id, lock=True)

    if slot.student_id == student.id:
        raise already_booked()
    if slot.status != SlotStatus.OPEN.value or slot.student_id is not None:
        raise slot_not_available()

    existing_booking = db.scalar(
        select(Slot.id).where(
            Slot.session_id == session.id,
            Slot.student_id == student.id,
        )
    )
    if existing_booking is not None:
        raise already_booked()

    mark_slot_booked(slot, student.id, now)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if is_session_student_conflict(exc):
            raise already_booked() from exc
        raise slot_not_available() from exc
    db.refresh(slot)
    return slot


def cancel_booking(
    db: Session,
    *,
    session_id: int,
    slot_id: int,
    student: User,
    now: datetime,
) -> Slot:
    session = get_session(db, session_id)
    ensure_session_open(session)
    slot = get_session_slot(db, session.id, slot_id, lock=True)

    if (
        slot.student_id != student.id
        or slot.status != SlotStatus.WAITING.value
    ):
        raise booking_not_found()

    _mark_open(slot, now)
    db.commit()
    db.refresh(slot)
    return slot


def assign_slot(
    db: Session,
    *,
    session_id: int,
    slot_id: int,
    instructor: User,
    student_id: int,
    now: datetime,
) -> Slot:
    session = get_owned_session(db, session_id, instructor)
    ensure_session_open(session)

    student = db.get(User, student_id)
    if student is None:
        raise AppError(404, "student_not_found", "Student account not found.")
    if student.role != Role.STUDENT.value:
        raise AppError(
            422,
            "invalid_student",
            "Target account must be a student.",
        )

    slot = get_session_slot(db, session.id, slot_id, lock=True)
    if (
        slot.student_id == student.id
        and slot.status == SlotStatus.WAITING.value
    ):
        return slot
    if slot.status != SlotStatus.OPEN.value or slot.student_id is not None:
        raise slot_not_available()

    existing_booking = db.scalar(
        select(Slot)
        .where(
            Slot.session_id == session.id,
            Slot.student_id == student.id,
        )
        .with_for_update()
    )
    if existing_booking is not None:
        _mark_open(existing_booking, now)
        db.flush()

    mark_slot_booked(slot, student.id, now)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if is_session_student_conflict(exc):
            raise already_booked() from exc
        raise slot_not_available() from exc
    db.refresh(slot)
    return slot
