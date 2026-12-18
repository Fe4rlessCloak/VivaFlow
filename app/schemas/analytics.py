from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from app.models.session import LiveBreakStatus, SessionStatus, SlotStatus


class SlotProgress(BaseModel):
    total: int
    open: int
    waiting: int
    checked_in: int
    in_progress: int
    completed: int
    no_show: int


class DurationSummary(BaseModel):
    planned_minutes: int
    completed_count: int
    average_minutes: float | None
    min_minutes: float | None
    max_minutes: float | None
    actual_durations_minutes: list[float]


class ScoreDistribution(BaseModel):
    count: int
    mean: float | None
    median: float | None
    min: float | None
    max: float | None


class PerTAAnalytics(BaseModel):
    ta_id: int
    ta_full_name: str
    lane_id: int
    lane_order: int
    evaluation_count: int
    average_final_score: float | None
    average_raw_weighted_score: float | None
    average_awarded_percent: float | None


class PenaltySummary(BaseModel):
    evaluated_count: int
    penalized_count: int
    average_penalty_percent: float | None
    total_penalty_percent: float
    average_deduction: float | None
    total_deduction: float
    override_count: int


class CurrentSlot(BaseModel):
    slot_id: int
    slot_number: int
    student_id: int | None
    student_full_name: str | None
    student_registration_number: str | None
    actual_start: datetime | None


class LaneLiveStatus(BaseModel):
    lane_id: int
    lane_order: int
    ta_id: int
    ta_full_name: str
    slot_progress: SlotProgress
    current_slot: CurrentSlot | None
    on_break: bool
    break_ends_at: datetime | None
    break_status: LiveBreakStatus | None
    pending_break_ends_at: datetime | None


class SessionAnalyticsRead(BaseModel):
    session_id: int
    status: SessionStatus
    generated_at: datetime
    slot_progress: SlotProgress
    duration: DurationSummary
    score_distribution: ScoreDistribution
    per_ta: list[PerTAAnalytics]
    penalty: PenaltySummary
    lanes: list[LaneLiveStatus]


class ConsistencyCell(BaseModel):
    ta_id: int
    ta_full_name: str
    lane_id: int
    lane_order: int
    evaluation_count: int
    average_awarded_percent: float | None
    deviation_percentage_points: float | None
    flagged: bool


class CriterionConsistency(BaseModel):
    criterion_id: int
    title: str
    max_score: float
    weight_percent: float
    display_order: int
    session_mean_awarded_percent: float | None
    by_ta: list[ConsistencyCell]


class OverallConsistencyCell(BaseModel):
    ta_id: int
    ta_full_name: str
    lane_id: int
    lane_order: int
    evaluation_count: int
    average_final_score: float | None
    deviation_percentage_points: float | None
    flagged: bool


class TAConsistencyViewRead(BaseModel):
    session_id: int
    status: SessionStatus
    informational_only: Literal[True] = True
    note: str
    threshold_percentage_points: float = 15.0
    session_mean_final_score: float | None
    overall_by_ta: list[OverallConsistencyCell]
    criteria: list[CriterionConsistency]
