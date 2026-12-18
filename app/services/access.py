"""Shared Evaluation Session/Lane/Slot lookup and authorization guards.

Unowned resources look nonexistent (``404``) so callers cannot probe for
other instructors' or TAs' Evaluation Sessions.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.session import (
    EvaluationSession,
    Lane,
    SessionStatus,
    Slot,
)
from app.models.user import Role, User


def session_not_found() -> AppError:
    return AppError(404, "session_not_found", "Evaluation Session not found.")


def lane_not_found() -> AppError:
    return AppError(404, "lane_not_found", "Lane not found.")


def slot_not_found() -> AppError:
    return AppError(404, "slot_not_found", "Slot not found.")


def slot_not_booked() -> AppError:
    return AppError(
        404,
        "slot_not_booked",
        "You do not have a Slot booked in this Evaluation Session.",
    )


def forbidden(
    message: str = "You do not have permission to perform this action.",
) -> AppError:
    return AppError(403, "forbidden", message)


def session_not_active() -> AppError:
    return AppError(
        409,
        "session_not_active",
        "Evaluation Session is not active.",
    )


def session_not_open() -> AppError:
    return AppError(
        409,
        "session_not_open",
        "Evaluation Session is not open for Slot changes.",
    )


def ensure_session_active(session: EvaluationSession) -> None:
    if session.status != SessionStatus.ACTIVE.value:
        raise session_not_active()


def ensure_session_open(session: EvaluationSession) -> None:
    if session.status != SessionStatus.OPEN.value:
        raise session_not_open()


def get_session(
    db: Session, session_id: int, *, lock: bool = False
) -> EvaluationSession:
    if lock:
        session = db.scalar(
            select(EvaluationSession)
            .where(EvaluationSession.id == session_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    else:
        session = db.get(EvaluationSession, session_id)
    if session is None:
        raise session_not_found()
    return session


def get_owned_session(
    db: Session,
    session_id: int,
    instructor: User,
    *,
    lock: bool = False,
) -> EvaluationSession:
    """Return the Evaluation Session only when ``instructor`` owns it."""
    statement = select(EvaluationSession).where(
        EvaluationSession.id == session_id,
        EvaluationSession.instructor_id == instructor.id,
    )
    if lock:
        statement = statement.with_for_update().execution_options(
            populate_existing=True
        )
    session = db.scalar(statement)
    if session is None:
        raise session_not_found()
    return session


def require_instructor(
    user: User, *, message: str = "Instructor access is required."
) -> None:
    if Role(user.role) != Role.INSTRUCTOR:
        raise forbidden(message)


def get_staff_session(
    db: Session, session_id: int, actor: User, *, lock: bool = False
) -> EvaluationSession:
    """Return an Evaluation Session the instructor owns or the TA has a Lane in."""
    session = get_session(db, session_id, lock=lock)
    role = Role(actor.role)
    if role == Role.INSTRUCTOR:
        if session.instructor_id != actor.id:
            raise session_not_found()
        return session
    if role == Role.TA:
        lane_id = db.scalar(
            select(Lane.id).where(
                Lane.session_id == session.id,
                Lane.ta_id == actor.id,
            )
        )
        if lane_id is None:
            raise session_not_found()
        return session
    raise forbidden()


def get_session_slot(
    db: Session,
    session_id: int,
    slot_id: int,
    *,
    lock: bool = False,
) -> Slot:
    statement = select(Slot).where(
        Slot.id == slot_id,
        Slot.session_id == session_id,
    )
    if lock:
        statement = statement.with_for_update()
    slot = db.scalar(statement)
    if slot is None:
        raise slot_not_found()
    return slot


def resolve_staff_lane(
    db: Session,
    *,
    session_id: int,
    lane_id: int,
    user: User,
) -> tuple[EvaluationSession, Lane]:
    """Return the Evaluation Session and Lane when the staff user may access that Lane.

    Owning instructors may access any Lane in their Evaluation Session. TAs
    may access only the Lane assigned to them. Unowned resources look
    nonexistent.
    """
    session = get_session(db, session_id)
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
    raise forbidden("Staff access is required.")


def resolve_staff_slot_context(
    db: Session,
    *,
    session_id: int,
    slot_id: int,
    user: User,
) -> tuple[EvaluationSession, Lane, Slot]:
    session = get_session(db, session_id)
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
    raise forbidden("Staff access is required.")
