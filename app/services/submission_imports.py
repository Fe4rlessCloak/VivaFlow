from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.errors import AppError
from app.models.evaluation import Evaluation
from app.models.session import EvaluationSession, Lane, SessionStatus, Slot
from app.models.submission_import import (
    SubmissionImport,
    SubmissionImportOutcome,
    SubmissionImportRow,
)
from app.models.user import Role, User
from app.services.accounts import normalize_registration_number

EXPECTED_HEADER = ["reg_no", "submitted_at"]


def session_not_found() -> AppError:
    return AppError(404, "session_not_found", "Evaluation session not found.")


def submission_import_not_allowed(session: EvaluationSession) -> AppError:
    return AppError(
        409,
        "submission_import_not_allowed",
        "Submission Import is only allowed while the Evaluation Session is "
        "open or active.",
        details={"session_status": session.status},
    )


def invalid_import_header(actual: list[str]) -> AppError:
    return AppError(
        422,
        "invalid_submission_import_header",
        "Submission Import CSV header must be exactly 'reg_no,submitted_at'.",
        details={"expected": EXPECTED_HEADER, "actual": actual},
    )


def invalid_import_payload(message: str) -> AppError:
    return AppError(
        422,
        "invalid_submission_import_payload",
        message,
    )


def submission_import_not_found() -> AppError:
    return AppError(
        404,
        "submission_import_not_found",
        "Submission Import not found.",
    )


def _get_authorized_session(
    db: Session, session_id: int, actor: User
) -> EvaluationSession:
    session = db.get(EvaluationSession, session_id)
    if session is None:
        raise session_not_found()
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
    raise AppError(
        403,
        "forbidden",
        "You do not have permission to perform this action.",
    )


def _parse_timestamp(
    raw_value: str, timezone_name: str
) -> tuple[datetime | None, str | None]:
    value = raw_value.strip()
    if not value:
        return None, "Submitted_at timestamp is missing."
    candidate = value
    if candidate.endswith(("Z", "z")):
        candidate = candidate[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None, "Submitted_at must be a valid ISO 8601 timestamp."
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(timezone_name))
    normalized = parsed.astimezone(timezone.utc)
    return normalized, None


@dataclass
class _RowDraft:
    row_number: int
    reg_no: str
    submitted_at: str | None
    parsed_submitted_at: datetime | None
    outcome: SubmissionImportOutcome
    message: str
    student_id: int | None = None
    slot_id: int | None = None
    lane_id: int | None = None


def _parse_csv(
    db: Session,
    *,
    session: EvaluationSession,
    csv_text: str,
    now: datetime,
) -> list[_RowDraft]:
    text = csv_text.removeprefix("\ufeff")
    reader = csv.reader(io.StringIO(text))

    header_found = False
    drafts: list[_RowDraft] = []
    try:
        for index, record in enumerate(reader, start=1):
            cells = [cell.strip() for cell in record]
            if not header_found:
                if not any(cells):
                    continue
                header_found = True
                if cells != EXPECTED_HEADER:
                    raise invalid_import_header(cells)
                continue

            if not any(cells):
                continue

            row_number = index
            if len(cells) != 2:
                reg_no = cells[0] if cells else ""
                submitted_raw = (
                    cells[1] if len(cells) >= 2 and cells[1] else None
                )
                drafts.append(
                    _RowDraft(
                        row_number=row_number,
                        reg_no=reg_no,
                        submitted_at=submitted_raw,
                        parsed_submitted_at=None,
                        outcome=SubmissionImportOutcome.INVALID,
                        message=(
                            "Row must have exactly 2 columns: reg_no and "
                            "submitted_at."
                        ),
                    )
                )
                continue

            raw_reg_no, raw_submitted_at = cells
            submitted_raw = raw_submitted_at or None
            parsed, timestamp_error = _parse_timestamp(
                raw_submitted_at, session.timezone
            )

            if not raw_reg_no:
                drafts.append(
                    _RowDraft(
                        row_number=row_number,
                        reg_no=raw_reg_no,
                        submitted_at=submitted_raw,
                        parsed_submitted_at=parsed,
                        outcome=SubmissionImportOutcome.INVALID,
                        message="Registration number is missing.",
                    )
                )
                continue

            if timestamp_error is not None:
                drafts.append(
                    _RowDraft(
                        row_number=row_number,
                        reg_no=raw_reg_no,
                        submitted_at=submitted_raw,
                        parsed_submitted_at=None,
                        outcome=SubmissionImportOutcome.INVALID,
                        message=timestamp_error,
                    )
                )
                continue
            assert parsed is not None

            normalized_reg_no = normalize_registration_number(raw_reg_no)
            student = db.scalar(
                select(User).where(
                    User.registration_number == normalized_reg_no
                )
            )
            if student is None or student.role != Role.STUDENT.value:
                drafts.append(
                    _RowDraft(
                        row_number=row_number,
                        reg_no=raw_reg_no,
                        submitted_at=submitted_raw,
                        parsed_submitted_at=parsed,
                        outcome=SubmissionImportOutcome.UNKNOWN_REG_NO,
                        message=(
                            "No student account matches this registration "
                            "number."
                        ),
                    )
                )
                continue

            slot = db.scalar(
                select(Slot)
                .where(
                    Slot.session_id == session.id,
                    Slot.student_id == student.id,
                )
                .with_for_update()
            )
            if slot is None:
                drafts.append(
                    _RowDraft(
                        row_number=row_number,
                        reg_no=raw_reg_no,
                        submitted_at=submitted_raw,
                        parsed_submitted_at=parsed,
                        outcome=SubmissionImportOutcome.NOT_BOOKED,
                        message=(
                            "Student is not booked in this Evaluation Session."
                        ),
                        student_id=student.id,
                    )
                )
                continue

            evaluation = db.scalar(
                select(Evaluation).where(Evaluation.slot_id == slot.id)
            )
            if (
                evaluation is not None
                and evaluation.finalized_at is not None
            ):
                drafts.append(
                    _RowDraft(
                        row_number=row_number,
                        reg_no=raw_reg_no,
                        submitted_at=submitted_raw,
                        parsed_submitted_at=parsed,
                        outcome=SubmissionImportOutcome.FLAGGED_FINALIZED,
                        message=(
                            "Row matches a finalized Evaluation; submission "
                            "time was not changed."
                        ),
                        student_id=student.id,
                        slot_id=slot.id,
                        lane_id=slot.lane_id,
                    )
                )
                continue

            slot.submission_time = parsed
            slot.updated_at = now
            drafts.append(
                _RowDraft(
                    row_number=row_number,
                    reg_no=raw_reg_no,
                    submitted_at=submitted_raw,
                    parsed_submitted_at=parsed,
                    outcome=SubmissionImportOutcome.APPLIED,
                    message="Submission time applied to Slot.",
                    student_id=student.id,
                    slot_id=slot.id,
                    lane_id=slot.lane_id,
                )
            )
    except csv.Error as exc:
        raise invalid_import_payload(
            "Submission Import CSV could not be parsed."
        ) from exc

    if not header_found:
        raise invalid_import_header([])
    return drafts


def create_submission_import(
    db: Session,
    *,
    session_id: int,
    actor: User,
    csv_text: str,
    original_filename: str | None,
    now: datetime,
    commit: bool = True,
) -> SubmissionImport:
    session = _get_authorized_session(db, session_id, actor)
    if session.status not in (
        SessionStatus.OPEN.value,
        SessionStatus.ACTIVE.value,
    ):
        raise submission_import_not_allowed(session)

    drafts = _parse_csv(db, session=session, csv_text=csv_text, now=now)
    record = SubmissionImport(
        session_id=session.id,
        uploaded_by_id=actor.id,
        original_filename=original_filename,
        created_at=now,
        updated_at=now,
    )
    db.add(record)
    db.flush()
    for draft in drafts:
        db.add(
            SubmissionImportRow(
                submission_import_id=record.id,
                row_number=draft.row_number,
                reg_no=draft.reg_no,
                submitted_at_raw=draft.submitted_at,
                parsed_submitted_at=draft.parsed_submitted_at,
                outcome=draft.outcome.value,
                message=draft.message,
                student_id=draft.student_id,
                slot_id=draft.slot_id,
                lane_id=draft.lane_id,
            )
        )
    if not commit:
        db.flush()
        return record
    db.commit()
    loaded = db.scalar(
        select(SubmissionImport)
        .options(selectinload(SubmissionImport.rows))
        .where(SubmissionImport.id == record.id)
    )
    assert loaded is not None
    return loaded


def list_submission_imports(
    db: Session,
    *,
    session_id: int,
    actor: User,
    limit: int = 50,
    offset: int = 0,
) -> list[SubmissionImport]:
    session = _get_authorized_session(db, session_id, actor)
    return list(
        db.scalars(
            select(SubmissionImport)
            .options(selectinload(SubmissionImport.rows))
            .where(SubmissionImport.session_id == session.id)
            .order_by(SubmissionImport.id)
            .offset(offset)
            .limit(limit)
        ).all()
    )


def get_submission_import(
    db: Session,
    *,
    session_id: int,
    import_id: int,
    actor: User,
) -> SubmissionImport:
    session = _get_authorized_session(db, session_id, actor)
    record = db.scalar(
        select(SubmissionImport)
        .options(selectinload(SubmissionImport.rows))
        .where(
            SubmissionImport.id == import_id,
            SubmissionImport.session_id == session.id,
        )
    )
    if record is None:
        raise submission_import_not_found()
    return record
