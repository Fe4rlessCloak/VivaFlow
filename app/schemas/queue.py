from datetime import datetime

from pydantic import BaseModel, ConfigDict, field_validator

from app.models.queue import QueueEventType
from app.models.session import SessionStatus, SlotStatus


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
