from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from app.models.session import BreakType, SessionStatus, SlotStatus


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _normalize_aware_datetime(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamps must be timezone-aware.")
    return value.astimezone(timezone.utc)


def _validate_timezone_name(value: str) -> str:
    candidate = value.strip()
    if not candidate:
        raise ValueError("Timezone is required.")
    try:
        ZoneInfo(candidate)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError("Unknown timezone.") from exc
    return candidate


def _strip_text(value: object) -> object:
    if isinstance(value, str):
        return value.strip()
    return value


def _validate_penalty_tiers(tiers: list[PenaltyTier]) -> list[PenaltyTier]:
    previous: int | None = None
    for tier in tiers:
        if previous is not None and tier.min_late_minutes <= previous:
            raise ValueError(
                "Late penalty tiers must have strictly ascending "
                "min_late_minutes thresholds with no duplicates."
            )
        previous = tier.min_late_minutes
    return tiers


class PenaltyTier(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    min_late_minutes: int = Field(ge=0)
    penalty_percent: float = Field(ge=0, le=100)


class SessionCreate(StrictRequest):
    title: str = Field(min_length=1, max_length=200)
    course_code: str = Field(min_length=1, max_length=64)
    start_time: datetime
    end_time: datetime
    slot_duration_mins: int = Field(ge=1)
    grace_minutes: int = Field(default=5, ge=0)
    requeue_window: int = Field(default=3, ge=0)
    submission_deadline: datetime | None = None
    penalty_tiers: list[PenaltyTier] = Field(default_factory=list)
    timezone: str = "Asia/Karachi"

    @field_validator("title", "course_code", mode="before")
    @classmethod
    def _strip_required_text(cls, value: object) -> object:
        return _strip_text(value)

    @field_validator("start_time", "end_time", "submission_deadline", mode="after")
    @classmethod
    def _normalize_datetimes(cls, value: datetime | None) -> datetime | None:
        return _normalize_aware_datetime(value)

    @field_validator("timezone", mode="after")
    @classmethod
    def _check_timezone(cls, value: str) -> str:
        return _validate_timezone_name(value)

    @field_validator("penalty_tiers", mode="after")
    @classmethod
    def _check_penalty_tiers(
        cls, value: list[PenaltyTier]
    ) -> list[PenaltyTier]:
        return _validate_penalty_tiers(value)

    @model_validator(mode="after")
    def _check_window(self) -> SessionCreate:
        if self.start_time >= self.end_time:
            raise ValueError("start_time must be before end_time.")
        return self


class SessionUpdate(StrictRequest):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    course_code: str | None = Field(default=None, min_length=1, max_length=64)
    start_time: datetime | None = None
    end_time: datetime | None = None
    slot_duration_mins: int | None = Field(default=None, ge=1)
    grace_minutes: int | None = Field(default=None, ge=0)
    requeue_window: int | None = Field(default=None, ge=0)
    submission_deadline: datetime | None = None
    penalty_tiers: list[PenaltyTier] | None = None
    timezone: str | None = None

    @field_validator("title", "course_code", mode="before")
    @classmethod
    def _strip_required_text(cls, value: object) -> object:
        return _strip_text(value)

    @field_validator("start_time", "end_time", "submission_deadline", mode="after")
    @classmethod
    def _normalize_datetimes(cls, value: datetime | None) -> datetime | None:
        return _normalize_aware_datetime(value)

    @field_validator("timezone", mode="after")
    @classmethod
    def _check_timezone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_timezone_name(value)

    @field_validator("penalty_tiers", mode="after")
    @classmethod
    def _check_penalty_tiers(
        cls, value: list[PenaltyTier] | None
    ) -> list[PenaltyTier] | None:
        if value is None:
            return None
        return _validate_penalty_tiers(value)

    @model_validator(mode="after")
    def _check_fields(self) -> SessionUpdate:
        non_nullable = {
            "title",
            "course_code",
            "start_time",
            "end_time",
            "slot_duration_mins",
            "grace_minutes",
            "requeue_window",
            "timezone",
        }
        for field_name in self.model_fields_set & non_nullable:
            if getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null.")
        return self


class RubricCriterionCreate(StrictRequest):
    title: str = Field(min_length=1, max_length=200)
    max_score: float = Field(gt=0)
    weight_percent: float = Field(gt=0, le=100)
    display_order: int | None = Field(default=None, ge=1)

    @field_validator("title", mode="before")
    @classmethod
    def _strip_title(cls, value: object) -> object:
        return _strip_text(value)


class RubricCriterionUpdate(StrictRequest):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    max_score: float | None = Field(default=None, gt=0)
    weight_percent: float | None = Field(default=None, gt=0, le=100)
    display_order: int | None = Field(default=None, ge=1)

    @field_validator("title", mode="before")
    @classmethod
    def _strip_title(cls, value: object) -> object:
        return _strip_text(value)

    @model_validator(mode="after")
    def _check_non_null(self) -> RubricCriterionUpdate:
        for field_name in self.model_fields_set:
            if getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null.")
        return self


class RubricReorderRequest(StrictRequest):
    criterion_ids: list[int]


class LaneCreate(StrictRequest):
    ta_id: int = Field(gt=0)


class LaneUpdate(StrictRequest):
    ta_id: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _check_ta_id(self) -> LaneUpdate:
        if self.ta_id is None:
            raise ValueError("ta_id is required.")
        return self


class LaneBreakCreate(StrictRequest):
    after_slot_number: int | None = Field(default=None, ge=1)
    duration_mins: int | None = Field(default=None, ge=1)
    starts_at: datetime | None = None
    ends_at: datetime | None = None

    @field_validator("starts_at", "ends_at", mode="after")
    @classmethod
    def _normalize_datetimes(cls, value: datetime | None) -> datetime | None:
        return _normalize_aware_datetime(value)

    @model_validator(mode="after")
    def _check_break_shape(self) -> LaneBreakCreate:
        has_after_slot = self.after_slot_number is not None
        has_window = self.starts_at is not None or self.ends_at is not None
        if has_after_slot and has_window:
            raise ValueError(
                "Break must specify either after_slot_number or a clock "
                "window, not both."
            )
        if not has_after_slot and not has_window:
            raise ValueError(
                "Break must specify either after_slot_number or a clock window."
            )
        if has_after_slot:
            if self.duration_mins is None:
                raise ValueError("After-slot breaks require duration_mins.")
        else:
            if self.duration_mins is not None:
                raise ValueError(
                    "Clock-window breaks must not specify duration_mins."
                )
            if self.starts_at is None or self.ends_at is None:
                raise ValueError(
                    "Clock-window breaks require both starts_at and ends_at."
                )
            if self.starts_at >= self.ends_at:
                raise ValueError("starts_at must be before ends_at.")
        return self


class LaneBreakUpdate(StrictRequest):
    after_slot_number: int | None = Field(default=None, ge=1)
    duration_mins: int | None = Field(default=None, ge=1)
    starts_at: datetime | None = None
    ends_at: datetime | None = None

    @field_validator("starts_at", "ends_at", mode="after")
    @classmethod
    def _normalize_datetimes(cls, value: datetime | None) -> datetime | None:
        return _normalize_aware_datetime(value)

    @model_validator(mode="after")
    def _check_break_update(self) -> LaneBreakUpdate:
        if not self.model_fields_set:
            raise ValueError("At least one break field must be provided.")
        if self.after_slot_number is not None and (
            self.starts_at is not None or self.ends_at is not None
        ):
            raise ValueError(
                "Break must specify either after_slot_number or a clock "
                "window, not both."
            )
        if self.duration_mins is not None and (
            self.starts_at is not None or self.ends_at is not None
        ):
            raise ValueError(
                "Clock-window breaks must not specify duration_mins."
            )
        if (
            self.starts_at is not None
            and self.ends_at is not None
            and self.starts_at >= self.ends_at
        ):
            raise ValueError("starts_at must be before ends_at.")
        return self


class RubricCriterionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    session_id: int
    title: str
    max_score: float
    weight_percent: float
    display_order: int
    created_at: datetime
    updated_at: datetime


class RubricConfigResponse(BaseModel):
    rubric_criteria: list[RubricCriterionRead]
    weight_total: float


class LaneBreakRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    lane_id: int
    break_type: BreakType
    after_slot_number: int | None
    duration_mins: int | None
    starts_at: datetime | None
    ends_at: datetime | None
    created_at: datetime
    updated_at: datetime


class LaneRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    session_id: int
    ta_id: int
    lane_order: int
    breaks: list[LaneBreakRead] = Field(validation_alias="scheduled_breaks")
    created_at: datetime
    updated_at: datetime


class SlotRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    session_id: int
    lane_id: int
    student_id: int | None
    slot_number: int
    queue_position: int
    scheduled_start: datetime
    estimated_start: datetime | None
    check_in_time: datetime | None
    submission_time: datetime | None
    actual_start: datetime | None
    actual_end: datetime | None
    status: SlotStatus
    requeue_count: int
    created_at: datetime
    updated_at: datetime


class PublicLaneRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    lane_order: int
    ta_id: int
    ta_full_name: str


class PublicSlotRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    lane_id: int
    slot_number: int
    scheduled_start: datetime
    status: SlotStatus


class PublicSessionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    course_code: str
    start_time: datetime
    end_time: datetime
    slot_duration_mins: int
    status: SessionStatus
    timezone: str
    lanes: list[PublicLaneRead]
    slots: list[PublicSlotRead]


class SessionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    instructor_id: int
    title: str
    course_code: str
    start_time: datetime
    end_time: datetime
    slot_duration_mins: int
    grace_minutes: int
    requeue_window: int
    submission_deadline: datetime | None
    penalty_tiers: list[PenaltyTier]
    status: SessionStatus
    timezone: str
    rubric_criteria: list[RubricCriterionRead]
    rubric_weight_total: float
    lanes: list[LaneRead]
    slots: list[SlotRead]
    created_at: datetime
    updated_at: datetime
