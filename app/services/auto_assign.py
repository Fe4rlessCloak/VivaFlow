import random
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.session import (
    EvaluationSession,
    Lane,
    SessionStatus,
    Slot,
    SlotStatus,
)
from app.models.user import Role, User
from app.schemas.booking import (
    AutoAssignEntryRead,
    AutoAssignOutcome,
    AutoAssignResponse,
    AutoAssignSummary,
)
from app.services.accounts import normalize_email, normalize_registration_number
from app.services.bookings import (
    already_booked,
    is_session_student_conflict,
    mark_slot_booked,
    slot_not_available,
)


def _session_not_found() -> AppError:
    return AppError(404, "session_not_found", "Evaluation session not found.")


def _get_authorized_session(
    db: Session, session_id: int, actor: User
) -> EvaluationSession:
    session = db.get(EvaluationSession, session_id)
    if session is None:
        raise _session_not_found()
    if actor.role == Role.INSTRUCTOR.value:
        if session.instructor_id != actor.id:
            raise _session_not_found()
        return session
    if actor.role == Role.TA.value:
        lane_id = db.scalar(
            select(Lane.id).where(
                Lane.session_id == session.id,
                Lane.ta_id == actor.id,
            )
        )
        if lane_id is None:
            raise _session_not_found()
        return session
    raise AppError(
        403,
        "forbidden",
        "You do not have permission to perform this action.",
    )


def _ensure_open(session: EvaluationSession) -> None:
    if session.status != SessionStatus.OPEN.value:
        raise AppError(
            409,
            "session_not_open",
            "Evaluation Session is not open for booking changes.",
        )


def _lock_free_slots(db: Session, session_id: int) -> list[Slot]:
    return list(
        db.scalars(
            select(Slot)
            .join(Lane, Slot.lane_id == Lane.id)
            .where(
                Slot.session_id == session_id,
                Slot.status == SlotStatus.OPEN.value,
                Slot.student_id.is_(None),
            )
            .order_by(
                Slot.scheduled_start,
                Lane.lane_order,
                Lane.id,
                Slot.slot_number,
                Slot.id,
            )
            .with_for_update(of=Slot)
        ).all()
    )


def _resolve_student(db: Session, raw_entry: str) -> User | None:
    trimmed = raw_entry.strip()
    if not trimmed:
        return None
    if "@" in trimmed:
        normalized = normalize_email(trimmed)
        condition = User.email == normalized
    else:
        normalized = normalize_registration_number(trimmed)
        condition = User.registration_number == normalized
    return db.scalar(select(User).where(condition))


def auto_assign(
    db: Session,
    *,
    session_id: int,
    actor: User,
    entries: list[str],
    rng: random.Random,
    now: datetime,
) -> AutoAssignResponse:
    session = _get_authorized_session(db, session_id, actor)
    _ensure_open(session)

    booked_student_ids = set(
        db.scalars(
            select(Slot.student_id).where(
                Slot.session_id == session.id,
                Slot.student_id.is_not(None),
            )
        ).all()
    )

    reported: dict[int, AutoAssignEntryRead] = {}
    eligible: list[tuple[int, str, User]] = []
    seen_student_ids: set[int] = set()
    for row_number, raw_entry in enumerate(entries, start=1):
        if not raw_entry.strip():
            reported[row_number] = AutoAssignEntryRead(
                row_number=row_number,
                input=raw_entry,
                outcome=AutoAssignOutcome.INVALID,
                message="Entry is empty.",
            )
            continue
        user = _resolve_student(db, raw_entry)
        if user is None:
            reported[row_number] = AutoAssignEntryRead(
                row_number=row_number,
                input=raw_entry,
                outcome=AutoAssignOutcome.UNMATCHED,
                message="No account matches this registration number or email.",
            )
            continue
        if user.role != Role.STUDENT.value:
            reported[row_number] = AutoAssignEntryRead(
                row_number=row_number,
                input=raw_entry,
                outcome=AutoAssignOutcome.INELIGIBLE,
                message="Matched account is not a student account.",
            )
            continue
        if user.id in booked_student_ids:
            reported[row_number] = AutoAssignEntryRead(
                row_number=row_number,
                input=raw_entry,
                outcome=AutoAssignOutcome.ALREADY_BOOKED,
                student_id=user.id,
                message="Student already holds a Slot in this Evaluation Session.",
            )
            continue
        if user.id in seen_student_ids:
            reported[row_number] = AutoAssignEntryRead(
                row_number=row_number,
                input=raw_entry,
                outcome=AutoAssignOutcome.INELIGIBLE,
                student_id=user.id,
                message="Duplicate entry for this student in this request.",
            )
            continue
        seen_student_ids.add(user.id)
        eligible.append((row_number, raw_entry, user))

    free_slots = _lock_free_slots(db, session.id) if eligible else []
    rng.shuffle(eligible)

    assigned: dict[int, Slot] = {}
    for (row_number, _raw_entry, user), slot in zip(eligible, free_slots):
        mark_slot_booked(slot, user.id, now)
        assigned[row_number] = slot

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if is_session_student_conflict(exc):
            raise already_booked() from exc
        raise slot_not_available() from exc

    for row_number, raw_entry, user in eligible:
        slot = assigned.get(row_number)
        if slot is None:
            reported[row_number] = AutoAssignEntryRead(
                row_number=row_number,
                input=raw_entry,
                outcome=AutoAssignOutcome.OVERFLOW,
                student_id=user.id,
                message="No free Slot available.",
            )
            continue
        reported[row_number] = AutoAssignEntryRead(
            row_number=row_number,
            input=raw_entry,
            outcome=AutoAssignOutcome.ASSIGNED,
            student_id=user.id,
            slot_id=slot.id,
            lane_id=slot.lane_id,
            slot_number=slot.slot_number,
            scheduled_start=slot.scheduled_start,
            message=f"Assigned to Slot {slot.slot_number}.",
        )

    results = sorted(reported.values(), key=lambda entry: entry.row_number)
    counts = {outcome: 0 for outcome in AutoAssignOutcome}
    for entry in results:
        counts[entry.outcome] += 1
    summary = AutoAssignSummary(
        total=len(entries),
        assigned=counts[AutoAssignOutcome.ASSIGNED],
        already_booked=counts[AutoAssignOutcome.ALREADY_BOOKED],
        unmatched=counts[AutoAssignOutcome.UNMATCHED],
        ineligible=counts[AutoAssignOutcome.INELIGIBLE],
        invalid=counts[AutoAssignOutcome.INVALID],
        overflow=counts[AutoAssignOutcome.OVERFLOW],
    )
    return AutoAssignResponse(
        session_id=session.id,
        entries=results,
        summary=summary,
    )
