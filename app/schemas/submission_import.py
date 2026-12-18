from datetime import datetime

from pydantic import BaseModel

from app.models.submission_import import SubmissionImportOutcome


class SubmissionImportRowRead(BaseModel):
    row_number: int
    reg_no: str
    submitted_at: str | None
    parsed_submitted_at: datetime | None
    outcome: SubmissionImportOutcome
    message: str
    student_id: int | None
    slot_id: int | None
    lane_id: int | None


class SubmissionImportSummary(BaseModel):
    total: int
    applied: int
    unknown_reg_no: int
    not_booked: int
    invalid: int
    flagged_finalized: int


class SubmissionImportRead(BaseModel):
    id: int
    session_id: int
    uploaded_by_id: int
    created_at: datetime
    original_filename: str | None
    summary: SubmissionImportSummary
    rows: list[SubmissionImportRowRead]
