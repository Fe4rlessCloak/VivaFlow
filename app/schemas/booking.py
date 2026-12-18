from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field

from app.schemas.session import StrictRequest


class ManualAssignmentRequest(StrictRequest):
    student_id: int = Field(gt=0)


class AutoAssignRequest(StrictRequest):
    entries: list[str] = Field(min_length=1)


class AutoAssignOutcome(str, Enum):
    ASSIGNED = "assigned"
    ALREADY_BOOKED = "already_booked"
    UNMATCHED = "unmatched"
    INELIGIBLE = "ineligible"
    INVALID = "invalid"
    OVERFLOW = "overflow"


class AutoAssignEntryRead(BaseModel):
    row_number: int
    input: str
    outcome: AutoAssignOutcome
    student_id: int | None = None
    slot_id: int | None = None
    lane_id: int | None = None
    slot_number: int | None = None
    scheduled_start: datetime | None = None
    message: str


class AutoAssignSummary(BaseModel):
    total: int
    assigned: int
    already_booked: int
    unmatched: int
    ineligible: int
    invalid: int
    overflow: int


class AutoAssignResponse(BaseModel):
    session_id: int
    entries: list[AutoAssignEntryRead]
    summary: AutoAssignSummary
