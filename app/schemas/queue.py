from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.queue import QueueEventType
from app.models.session import (
    BreakType,
    LiveBreakStatus,
    SessionStatus,
    SlotStatus,
)


class LiveBreakCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    duration_mins: int = Field(ge=1)
    note: str | None = Field(default=None, max_length=500)

    @field_validator("note", mode="before")
    @classmethod
    def _strip_note(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return value


class LiveBreakRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    lane_id: int
    break_type: BreakType
    status: LiveBreakStatus
    duration_mins: int
    actor_id: int
    note: str | None = None
    starts_at: datetime | None
    ends_at: datetime | None
    created_at: datetime
    updated_at: datetime


class QueueEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    session_id: int
    lane_id: int
    slot_id: int | None
    event_type: QueueEventType
    actor_id: int | None
    delta_minutes: int | None
    reason: str | None
    created_at: datetime


class StaffQueueSlotRead(BaseModel):
    id: int
    lane_id: int
    slot_number: int
    queue_position: int
    status: SlotStatus
    scheduled_start: datetime
    estimated_start: datetime | None
    check_in_time: datetime | None
    actual_start: datetime | None
    actual_end: datetime | None
    requeue_count: int
    student_id: int | None
    student_full_name: str | None
    student_registration_number: str | None
    student_email: str | None


class LaneQueueRead(BaseModel):
    session_id: int
    lane_id: int
    lane_order: int
    ta_id: int
    ta_full_name: str
    session_status: SessionStatus
    slot_duration_mins: int
    now: datetime
    on_break: bool = False
    break_ends_at: datetime | None = None
    break_status: LiveBreakStatus | None = None
    pending_break_ends_at: datetime | None = None
    in_progress_slot_id: int | None = None
    current_projected_end: datetime | None = None
    next_unresolved_slot_id: int | None = None
    slots: list[StaffQueueSlotRead]


class StudentLiveSlotRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    lane_id: int
    slot_number: int
    queue_position: int
    status: SlotStatus
    scheduled_start: datetime
    estimated_start: datetime | None
    check_in_time: datetime | None
    actual_start: datetime | None
    actual_end: datetime | None
    requeue_count: int


class StudentLiveViewRead(BaseModel):
    session_id: int
    lane_id: int
    position: int | None
    estimated_start: datetime | None
    viva_in_progress: bool
    current_projected_end: datetime | None
    on_break: bool = False
    break_ends_at: datetime | None = None
    break_status: LiveBreakStatus | None = None
    pending_break_ends_at: datetime | None = None
    slot: StudentLiveSlotRead


class QueueOverrideRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str

    @field_validator("reason", mode="before")
    @classmethod
    def _strip_reason(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("reason", mode="after")
    @classmethod
    def _require_reason(cls, value: str) -> str:
        if not value:
            raise ValueError("reason must be a non-empty string.")
        return value
