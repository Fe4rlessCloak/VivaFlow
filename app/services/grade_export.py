"""Instructor CSV grade export for an Evaluation Session."""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import select
from sqlalchemy.orm import Session, aliased

from app.core.errors import AppError
from app.models.evaluation import Evaluation
from app.models.session import EvaluationSession, Lane, Slot
from app.models.user import User
from app.services.access import get_owned_session, require_instructor
from app.services.analytics import ANALYTICS_STATUSES

GRADE_EXPORT_HEADER = [
    "registration_number",
    "full_name",
    "email",
    "lane",
    "ta",
    "slot_number",
    "scheduled_start",
    "check_in_time",
    "actual_start",
    "actual_end",
    "slot_status",
    "raw_weighted_score",
    "penalty_percent",
    "penalty_applied",
    "final_score",
    "finalized_at",
    "submission_time",
]


def export_not_available(session: EvaluationSession) -> AppError:
    return AppError(
        409,
        "export_not_available",
        "CSV grade export is only available while the Evaluation Session is "
        "active or completed.",
        details={"session_status": session.status},
    )


@dataclass(frozen=True)
class GradeExport:
    filename: str
    content: str


def _iso_utc(value: datetime | None) -> str:
    if value is None:
        return ""
    return (
        value.astimezone(timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _format_score(value: Decimal | None) -> str:
    if value is None:
        return ""
    quantized = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return format(quantized, "f")


def build_grade_export(
    db: Session,
    *,
    session_id: int,
    user: User,
) -> GradeExport:
    require_instructor(user)
    session = get_owned_session(db, session_id, user)
    if session.status not in ANALYTICS_STATUSES:
        raise export_not_available(session)

    student_user = aliased(User)
    ta_user = aliased(User)
    statement = (
        select(Slot, Lane, student_user, ta_user, Evaluation)
        .join(Lane, Slot.lane_id == Lane.id)
        .join(student_user, Slot.student_id == student_user.id)
        .join(ta_user, Lane.ta_id == ta_user.id)
        .outerjoin(Evaluation, Evaluation.slot_id == Slot.id)
        .where(
            Slot.session_id == session.id,
            Slot.student_id.is_not(None),
        )
        .order_by(
            Lane.lane_order,
            Lane.id,
            Slot.slot_number,
            Slot.id,
        )
    )
    rows = db.execute(statement).all()

    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(GRADE_EXPORT_HEADER)
    for slot, lane, student, ta, evaluation in rows:
        finalized = (
            evaluation is not None and evaluation.finalized_at is not None
        )
        writer.writerow(
            [
                student.registration_number,
                student.full_name,
                student.email,
                str(lane.lane_order),
                ta.full_name,
                str(slot.slot_number),
                _iso_utc(slot.scheduled_start),
                _iso_utc(slot.check_in_time),
                _iso_utc(slot.actual_start),
                _iso_utc(slot.actual_end),
                slot.status,
                _format_score(evaluation.raw_weighted_score) if finalized else "",
                _format_score(evaluation.penalty_percent) if finalized else "",
                (
                    ("true" if evaluation.penalty_applied else "false")
                    if finalized
                    else ""
                ),
                _format_score(evaluation.final_score) if finalized else "",
                _iso_utc(evaluation.finalized_at) if finalized else "",
                _iso_utc(slot.submission_time),
            ]
        )
    return GradeExport(
        filename=f"session-{session.id}-grades.csv",
        content=buffer.getvalue(),
    )
