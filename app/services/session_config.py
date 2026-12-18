"""Draft-configuration guards and validation for Evaluation Sessions."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.session import (
    BreakType,
    EvaluationSession,
    Lane,
    LaneBreak,
    SessionStatus,
)
from app.models.user import Role, User
from app.schemas.session import PenaltyTier
from app.services.access import lane_not_found
from app.services.scheduling import BreakSpec, generate_lane_slots


def ensure_draft(session: EvaluationSession) -> None:
    if session.status != SessionStatus.DRAFT.value:
        raise AppError(
            409,
            "session_not_draft",
            "Evaluation Session configuration can only be changed while draft.",
        )


def ensure_transition(
    session: EvaluationSession, expected: SessionStatus, target: SessionStatus
) -> None:
    if session.status != expected.value:
        raise AppError(
            409,
            "invalid_session_transition",
            f"Cannot transition Evaluation Session from '{session.status}' "
            f"to '{target.value}'.",
        )


def validate_ta(db: Session, ta_id: int) -> None:
    user = db.get(User, ta_id)
    if user is None or user.role != Role.TA.value:
        raise AppError(422, "invalid_ta", "Assigned TA must be an existing TA account.")


def get_lane(db: Session, session: EvaluationSession, lane_id: int) -> Lane:
    lane = db.scalar(
        select(Lane).where(Lane.id == lane_id, Lane.session_id == session.id)
    )
    if lane is None:
        raise lane_not_found()
    return lane


def get_scheduled_break(db: Session, lane: Lane, break_id: int) -> LaneBreak:
    lane_break = db.scalar(
        select(LaneBreak).where(
            LaneBreak.id == break_id,
            LaneBreak.lane_id == lane.id,
            LaneBreak.break_type == BreakType.SCHEDULED.value,
        )
    )
    if lane_break is None:
        raise AppError(404, "break_not_found", "Scheduled Break not found.")
    return lane_break


def validate_break_against_session(
    session: EvaluationSession,
    *,
    after_slot_number: int | None,
    duration_mins: int | None,
    starts_at,
    ends_at,
) -> None:
    if after_slot_number is not None:
        if duration_mins is None or duration_mins < 1:
            raise AppError(
                422,
                "validation_error",
                "After-slot breaks require a positive duration_mins.",
            )
        needed = timedelta(
            minutes=after_slot_number * session.slot_duration_mins
            + duration_mins
        )
        if needed > session.end_time - session.start_time:
            raise AppError(
                422,
                "validation_error",
                "Scheduled Break after_slot_number and duration_mins do not fit "
                "within the Evaluation Session window.",
            )
        return
    if duration_mins is not None:
        raise AppError(
            422,
            "validation_error",
            "Clock-window breaks must not specify duration_mins.",
        )
    if starts_at is None or ends_at is None or starts_at >= ends_at:
        raise AppError(422, "validation_error", "Invalid Break clock window.")
    if starts_at < session.start_time or ends_at > session.end_time:
        raise AppError(
            422,
            "validation_error",
            "Scheduled Break clock window must lie within the Evaluation Session window.",
        )


def validate_existing_breaks(
    session: EvaluationSession,
    *,
    start_time,
    end_time,
    slot_duration_mins: int,
) -> None:
    window = end_time - start_time
    for lane in session.lanes:
        for lane_break in lane.breaks:
            if lane_break.break_type != BreakType.SCHEDULED.value:
                continue
            if lane_break.after_slot_number is not None:
                if lane_break.duration_mins is None:
                    raise AppError(
                        422,
                        "validation_error",
                        "Existing after-slot Breaks must have a duration_mins.",
                    )
                needed = timedelta(
                    minutes=lane_break.after_slot_number * slot_duration_mins
                    + lane_break.duration_mins
                )
                if needed > window:
                    raise AppError(
                        422,
                        "validation_error",
                        "Existing scheduled Breaks no longer fit within the "
                        "Evaluation Session window.",
                    )
            else:
                if (
                    lane_break.starts_at is None
                    or lane_break.ends_at is None
                    or lane_break.starts_at < start_time
                    or lane_break.ends_at > end_time
                ):
                    raise AppError(
                        422,
                        "validation_error",
                        "Existing scheduled Break clock windows must lie within "
                        "the Evaluation Session window.",
                    )


def stored_penalty_tiers_valid(tiers: object) -> bool:
    if not isinstance(tiers, list):
        return False
    previous: int | None = None
    for item in tiers:
        try:
            tier = PenaltyTier.model_validate(item)
        except ValidationError:
            return False
        if previous is not None and tier.min_late_minutes <= previous:
            return False
        previous = tier.min_late_minutes
    return True


def validate_publishable(
    session: EvaluationSession,
) -> dict[int, list[tuple[int, datetime]]]:
    if not session.lanes:
        raise AppError(
            422,
            "no_lanes",
            "At least one TA/Lane is required to publish an Evaluation Session.",
        )
    if session.rubric_weight_total != Decimal("100"):
        raise AppError(
            422,
            "rubric_weights_not_100",
            "Rubric Criterion weights must total exactly 100%.",
            details={"weight_total": float(session.rubric_weight_total)},
        )
    if not stored_penalty_tiers_valid(session.penalty_tiers):
        raise AppError(
            422,
            "invalid_penalty_tiers",
            "Late Penalty tiers are invalid.",
        )
    if session.submission_deadline is None:
        raise AppError(
            422,
            "submission_deadline_required",
            "Submission Deadline is required to publish an Evaluation Session.",
        )

    slot_plan: dict[int, list[tuple[int, datetime]]] = {}
    for lane in session.lanes:
        break_specs: list[BreakSpec] = []
        for lane_break in lane.breaks:
            if lane_break.break_type != BreakType.SCHEDULED.value:
                continue
            try:
                validate_break_against_session(
                    session,
                    after_slot_number=lane_break.after_slot_number,
                    duration_mins=lane_break.duration_mins,
                    starts_at=lane_break.starts_at,
                    ends_at=lane_break.ends_at,
                )
            except AppError as exc:
                raise AppError(
                    422,
                    "invalid_scheduled_break",
                    "Scheduled Breaks must fit within the Evaluation Session "
                    "window.",
                ) from exc
            break_specs.append(
                BreakSpec(
                    after_slot_number=lane_break.after_slot_number,
                    duration_mins=lane_break.duration_mins,
                    starts_at=lane_break.starts_at,
                    ends_at=lane_break.ends_at,
                )
            )
        lane_slots = generate_lane_slots(
            window_start=session.start_time,
            window_end=session.end_time,
            slot_duration_mins=session.slot_duration_mins,
            breaks=break_specs,
        )
        if not lane_slots:
            raise AppError(
                422,
                "window_too_short",
                "The Evaluation Session window cannot fit at least one Slot "
                "for every Lane.",
            )
        slot_plan[lane.id] = lane_slots
    return slot_plan
