"""Read-only instructor analytics, TA Consistency View and CSV grade export."""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP, localcontext
from fractions import Fraction

from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased, selectinload

from app.core.errors import AppError
from app.models.evaluation import Evaluation
from app.models.session import (
    EvaluationSession,
    Lane,
    RubricCriterion,
    SessionStatus,
    Slot,
    SlotStatus,
)
from app.models.user import Role, User
from app.schemas.analytics import (
    CriterionConsistency,
    ConsistencyCell,
    DurationSummary,
    LaneLiveStatus,
    LiveViva,
    OverallConsistencyCell,
    PenaltySummary,
    PerTAAnalytics,
    ScoreDistribution,
    SessionAnalyticsRead,
    SlotProgress,
    TAConsistencyViewRead,
)
from app.services.live_queue import lane_break_view_state

CONSISTENCY_THRESHOLD_PERCENTAGE_POINTS = Decimal("15")
ANALYTICS_NOTE = (
    "Informational only: the TA Consistency View compares each assigned TA's "
    "average awarded percentage per Rubric Criterion and overall average final "
    "score with the session mean. It does not label misconduct or trigger any "
    "automatic action."
)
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
ANALYTICS_STATUSES = (
    SessionStatus.ACTIVE.value,
    SessionStatus.COMPLETED.value,
)
SLOT_STATUS_FIELDS = (
    SlotStatus.OPEN.value,
    SlotStatus.WAITING.value,
    SlotStatus.CHECKED_IN.value,
    SlotStatus.IN_PROGRESS.value,
    SlotStatus.COMPLETED.value,
    SlotStatus.NO_SHOW.value,
)


def session_not_found() -> AppError:
    return AppError(404, "session_not_found", "Evaluation session not found.")


def analytics_not_available(session: EvaluationSession) -> AppError:
    return AppError(
        409,
        "analytics_not_available",
        "Analytics are only available while the Evaluation Session is active "
        "or completed.",
        details={"session_status": session.status},
    )


def export_not_available(session: EvaluationSession) -> AppError:
    return AppError(
        409,
        "export_not_available",
        "CSV grade export is only available while the Evaluation Session is "
        "active or completed.",
        details={"session_status": session.status},
    )


def _round_fraction(value: Fraction) -> Decimal:
    with localcontext() as context:
        context.prec = 50
        decimal_value = Decimal(value.numerator) / Decimal(value.denominator)
        return decimal_value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _float_or_none(value: Decimal | None) -> float | None:
    return float(value) if value is not None else None


def _mean(values: list[Fraction]) -> Fraction | None:
    if not values:
        return None
    return sum(values, Fraction(0)) / len(values)


def _median(values: list[Fraction]) -> Fraction | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def _decimal_fraction(value: Decimal | int | None) -> Fraction | None:
    if value is None:
        return None
    return Fraction(value)


def _duration_fraction(slot: Slot) -> Fraction | None:
    if slot.actual_start is None or slot.actual_end is None:
        return None
    delta = slot.actual_end - slot.actual_start
    seconds = (
        Fraction(delta.days * 86400 + delta.seconds)
        + Fraction(delta.microseconds, 1_000_000)
    )
    return seconds / 60


def _progress_counts(slots: list[Slot]) -> SlotProgress:
    counts = {status: 0 for status in SLOT_STATUS_FIELDS}
    for slot in slots:
        counts[SlotStatus(slot.status).value] += 1
    return SlotProgress(total=len(slots), **counts)


def _get_owned_session(
    db: Session, session_id: int, instructor: User
) -> EvaluationSession:
    session = db.scalar(
        select(EvaluationSession).where(
            EvaluationSession.id == session_id,
            EvaluationSession.instructor_id == instructor.id,
        )
    )
    if session is None:
        raise session_not_found()
    return session


def _load_lanes(db: Session, session_id: int) -> list[Lane]:
    return list(
        db.scalars(
            select(Lane)
            .where(Lane.session_id == session_id)
            .options(
                selectinload(Lane.ta),
                selectinload(Lane.breaks),
            )
            .order_by(Lane.lane_order, Lane.id)
        ).all()
    )


def _load_slots(db: Session, session_id: int) -> list[Slot]:
    return list(
        db.scalars(
            select(Slot)
            .where(Slot.session_id == session_id)
            .options(selectinload(Slot.student))
            .order_by(Slot.lane_id, Slot.slot_number, Slot.id)
        ).all()
    )


def _load_criteria(db: Session, session_id: int) -> list[RubricCriterion]:
    return list(
        db.scalars(
            select(RubricCriterion)
            .where(RubricCriterion.session_id == session_id)
            .order_by(RubricCriterion.display_order, RubricCriterion.id)
        ).all()
    )


def _load_finalized_evaluations(
    db: Session, session_id: int
) -> list[Evaluation]:
    return list(
        db.scalars(
            select(Evaluation)
            .join(Slot, Evaluation.slot_id == Slot.id)
            .where(
                Slot.session_id == session_id,
                Evaluation.finalized_at.is_not(None),
            )
            .options(selectinload(Evaluation.criterion_scores))
            .order_by(Evaluation.id)
        ).all()
    )


def _count_penalty_overrides(db: Session, session_id: int) -> int:
    """Count finalized Evaluations whose Late Penalty was overridden."""
    return int(
        db.scalar(
            select(func.count(Evaluation.id))
            .join(Slot, Evaluation.slot_id == Slot.id)
            .where(
                Slot.session_id == session_id,
                Evaluation.finalized_at.is_not(None),
                Evaluation.penalty_overridden.is_(True),
            )
        )
        or 0
    )


def _build_analytics(
    db: Session,
    session: EvaluationSession,
    *,
    now: datetime,
) -> SessionAnalyticsRead:
    lanes = _load_lanes(db, session.id)
    slots = _load_slots(db, session.id)
    criteria = _load_criteria(db, session.id)
    criteria_by_id = {criterion.id: criterion for criterion in criteria}
    evaluations = _load_finalized_evaluations(db, session.id)
    slot_by_id = {slot.id: slot for slot in slots}
    slots_by_lane: dict[int, list[Slot]] = {lane.id: [] for lane in lanes}
    for slot in slots:
        slots_by_lane.setdefault(slot.lane_id, []).append(slot)

    finalized_by_lane: dict[int, list[Evaluation]] = {
        lane.id: [] for lane in lanes
    }
    for evaluation in evaluations:
        slot = slot_by_id.get(evaluation.slot_id)
        if slot is not None and slot.lane_id in finalized_by_lane:
            finalized_by_lane[slot.lane_id].append(evaluation)

    # Duration: completed Slots' actual_end - actual_start.
    lanes_by_id = {lane.id: lane for lane in lanes}
    duration_values: list[Fraction] = []
    ordered_completed = sorted(
        (
            slot
            for slot in slots
            if slot.status == SlotStatus.COMPLETED.value
            and slot.actual_start is not None
            and slot.actual_end is not None
        ),
        key=lambda slot: (
            lanes_by_id.get(slot.lane_id).lane_order
            if lanes_by_id.get(slot.lane_id) is not None
            else 0,
            slot.lane_id,
            slot.slot_number,
            slot.id,
        ),
    )
    for slot in ordered_completed:
        duration = _duration_fraction(slot)
        if duration is not None:
            duration_values.append(duration)
    duration_average = _mean(duration_values)
    duration_min = min(duration_values) if duration_values else None
    duration_max = max(duration_values) if duration_values else None
    duration_summary = DurationSummary(
        planned_minutes=session.slot_duration_mins,
        completed_count=len(duration_values),
        average_minutes=_float_or_none(
            _round_fraction(duration_average)
            if duration_average is not None
            else None
        ),
        min_minutes=_float_or_none(
            _round_fraction(duration_min) if duration_min is not None else None
        ),
        max_minutes=_float_or_none(
            _round_fraction(duration_max) if duration_max is not None else None
        ),
        actual_durations_minutes=[
            float(_round_fraction(value)) for value in duration_values
        ],
    )

    # Score distribution over finalized Evaluations' final_score.
    final_scores = [
        _decimal_fraction(evaluation.final_score)
        for evaluation in evaluations
        if evaluation.final_score is not None
    ]
    final_scores = [score for score in final_scores if score is not None]
    score_mean = _mean(final_scores)
    score_median = _median(final_scores)
    score_distribution = ScoreDistribution(
        count=len(final_scores),
        mean=_float_or_none(
            _round_fraction(score_mean) if score_mean is not None else None
        ),
        median=_float_or_none(
            _round_fraction(score_median) if score_median is not None else None
        ),
        min=_float_or_none(
            _round_fraction(min(final_scores)) if final_scores else None
        ),
        max=_float_or_none(
            _round_fraction(max(final_scores)) if final_scores else None
        ),
    )

    # Per-TA averages, grouped by each Lane's assigned TA (all finalized
    # Evaluations whose Slot belongs to that Lane).
    per_ta: list[PerTAAnalytics] = []
    for lane in lanes:
        lane_evaluations = finalized_by_lane.get(lane.id, [])
        lane_final = [
            Fraction(evaluation.final_score)
            for evaluation in lane_evaluations
            if evaluation.final_score is not None
        ]
        lane_raw = [
            Fraction(evaluation.raw_weighted_score)
            for evaluation in lane_evaluations
            if evaluation.raw_weighted_score is not None
        ]
        awarded_percentages: list[Fraction] = []
        for evaluation in lane_evaluations:
            for score in evaluation.criterion_scores:
                criterion = criteria_by_id.get(score.criterion_id)
                if criterion is None or criterion.max_score == 0:
                    continue
                awarded_percentages.append(
                    Fraction(score.awarded_score)
                    / Fraction(criterion.max_score)
                    * 100
                )
        average_final = _mean(lane_final)
        average_raw = _mean(lane_raw)
        average_awarded = _mean(awarded_percentages)
        per_ta.append(
            PerTAAnalytics(
                ta_id=lane.ta_id,
                ta_full_name=lane.ta.full_name,
                lane_id=lane.id,
                lane_order=lane.lane_order,
                evaluation_count=len(lane_evaluations),
                average_final_score=_float_or_none(
                    _round_fraction(average_final)
                    if average_final is not None
                    else None
                ),
                average_raw_weighted_score=_float_or_none(
                    _round_fraction(average_raw)
                    if average_raw is not None
                    else None
                ),
                average_awarded_percent=_float_or_none(
                    _round_fraction(average_awarded)
                    if average_awarded is not None
                    else None
                ),
            )
        )

    # Penalty summary over finalized Evaluations.
    penalized = [
        evaluation for evaluation in evaluations if evaluation.penalty_applied
    ]
    penalty_percent_values = [
        Fraction(evaluation.penalty_percent) for evaluation in penalized
    ]
    average_penalty_percent = _mean(penalty_percent_values)
    total_penalty_percent = sum(penalty_percent_values, Fraction(0))
    deductions: list[Fraction] = []
    for evaluation in evaluations:
        if (
            evaluation.raw_weighted_score is not None
            and evaluation.final_score is not None
        ):
            deduction = Fraction(evaluation.raw_weighted_score) - Fraction(
                evaluation.final_score
            )
            if deduction > 0:
                deductions.append(deduction)
    penalized_deductions = [
        Fraction(evaluation.raw_weighted_score)
        - Fraction(evaluation.final_score)
        for evaluation in penalized
        if evaluation.raw_weighted_score is not None
        and evaluation.final_score is not None
    ]
    average_deduction = _mean(penalized_deductions)
    total_deduction = sum(deductions, Fraction(0))
    penalty_summary = PenaltySummary(
        evaluated_count=len(evaluations),
        penalized_count=len(penalized),
        average_penalty_percent=_float_or_none(
            _round_fraction(average_penalty_percent)
            if average_penalty_percent is not None
            else None
        ),
        total_penalty_percent=float(_round_fraction(total_penalty_percent)),
        average_deduction=_float_or_none(
            _round_fraction(average_deduction)
            if average_deduction is not None
            else None
        ),
        total_deduction=float(_round_fraction(total_deduction)),
        override_count=_count_penalty_overrides(db, session.id),
    )

    # Live Lane status (per Lane identity, counts, current viva, Break state).
    lanes_status: list[LaneLiveStatus] = []
    for lane in lanes:
        lane_slots = slots_by_lane.get(lane.id, [])
        current_viva_slot = next(
            (
                slot
                for slot in lane_slots
                if slot.status == SlotStatus.IN_PROGRESS.value
            ),
            None,
        )
        current_viva = None
        if current_viva_slot is not None:
            student = current_viva_slot.student
            current_viva = LiveViva(
                slot_id=current_viva_slot.id,
                slot_number=current_viva_slot.slot_number,
                student_id=current_viva_slot.student_id,
                student_full_name=(
                    student.full_name if student is not None else None
                ),
                student_registration_number=(
                    student.registration_number
                    if student is not None
                    else None
                ),
                actual_start=current_viva_slot.actual_start,
            )
        if session.status == SessionStatus.COMPLETED.value:
            on_break = False
            break_ends_at = None
            break_status = None
            pending_break_ends_at = None
        else:
            (
                on_break,
                break_ends_at,
                break_status,
                pending_break_ends_at,
            ) = lane_break_view_state(
                lane,
                slots=lane_slots,
                session=session,
                now=now,
            )
        lanes_status.append(
            LaneLiveStatus(
                lane_id=lane.id,
                lane_order=lane.lane_order,
                ta_id=lane.ta_id,
                ta_full_name=lane.ta.full_name,
                slot_progress=_progress_counts(lane_slots),
                current_viva=current_viva,
                on_break=on_break,
                break_ends_at=break_ends_at,
                break_status=break_status,
                pending_break_ends_at=pending_break_ends_at,
            )
        )

    return SessionAnalyticsRead(
        session_id=session.id,
        status=SessionStatus(session.status),
        generated_at=now,
        slot_progress=_progress_counts(slots),
        duration=duration_summary,
        score_distribution=score_distribution,
        per_ta=per_ta,
        penalty=penalty_summary,
        lanes=lanes_status,
    )


def get_session_analytics(
    db: Session,
    *,
    session_id: int,
    user: User,
    now: datetime,
) -> SessionAnalyticsRead:
    if Role(user.role) != Role.INSTRUCTOR:
        raise AppError(403, "forbidden", "Instructor access is required.")
    session = _get_owned_session(db, session_id, user)
    if session.status not in ANALYTICS_STATUSES:
        raise analytics_not_available(session)
    return _build_analytics(db, session, now=now)


def _consistency_deviation(
    lane_average: Fraction | None,
    session_mean: Fraction | None,
) -> tuple[float | None, bool]:
    if lane_average is None or session_mean is None:
        return None, False
    raw_deviation = lane_average - session_mean
    flagged = abs(raw_deviation) > Fraction(
        CONSISTENCY_THRESHOLD_PERCENTAGE_POINTS
    )
    return float(_round_fraction(raw_deviation)), flagged


def get_ta_consistency_view(
    db: Session,
    *,
    session_id: int,
    user: User,
) -> TAConsistencyViewRead:
    if Role(user.role) != Role.INSTRUCTOR:
        raise AppError(403, "forbidden", "Instructor access is required.")
    session = _get_owned_session(db, session_id, user)
    if session.status not in ANALYTICS_STATUSES:
        raise analytics_not_available(session)

    lanes = _load_lanes(db, session.id)
    slots = _load_slots(db, session.id)
    criteria = _load_criteria(db, session.id)
    evaluations = _load_finalized_evaluations(db, session.id)
    slot_by_id = {slot.id: slot for slot in slots}

    finalized_by_lane: dict[int, list[Evaluation]] = {
        lane.id: [] for lane in lanes
    }
    for evaluation in evaluations:
        slot = slot_by_id.get(evaluation.slot_id)
        if slot is not None and slot.lane_id in finalized_by_lane:
            finalized_by_lane[slot.lane_id].append(evaluation)

    overall_values_by_lane: dict[int, list[Fraction]] = {}
    all_final_values: list[Fraction] = []
    for lane in lanes:
        values = [
            Fraction(evaluation.final_score)
            for evaluation in finalized_by_lane[lane.id]
            if evaluation.final_score is not None
        ]
        overall_values_by_lane[lane.id] = values
        all_final_values.extend(values)
    session_mean_final = _mean(all_final_values)

    overall_by_ta: list[OverallConsistencyCell] = []
    for lane in lanes:
        values = overall_values_by_lane[lane.id]
        lane_average = _mean(values)
        deviation, flagged = _consistency_deviation(
            lane_average, session_mean_final
        )
        overall_by_ta.append(
            OverallConsistencyCell(
                ta_id=lane.ta_id,
                ta_full_name=lane.ta.full_name,
                lane_id=lane.id,
                lane_order=lane.lane_order,
                evaluation_count=len(finalized_by_lane[lane.id]),
                average_final_score=_float_or_none(
                    _round_fraction(lane_average)
                    if lane_average is not None
                    else None
                ),
                deviation_percentage_points=deviation,
                flagged=flagged,
            )
        )

    criteria_consistency: list[CriterionConsistency] = []
    for criterion in criteria:
        max_score = Fraction(criterion.max_score)
        percentages_by_lane: dict[int, list[Fraction]] = {lane.id: [] for lane in lanes}
        all_percentages: list[Fraction] = []
        for lane in lanes:
            for evaluation in finalized_by_lane[lane.id]:
                score_row = next(
                    (
                        score
                        for score in evaluation.criterion_scores
                        if score.criterion_id == criterion.id
                    ),
                    None,
                )
                if score_row is None:
                    continue
                percentage = Fraction(score_row.awarded_score) / max_score * 100
                percentages_by_lane[lane.id].append(percentage)
                all_percentages.append(percentage)
        session_mean_awarded = _mean(all_percentages)
        cells: list[ConsistencyCell] = []
        for lane in lanes:
            values = percentages_by_lane[lane.id]
            lane_average = _mean(values)
            deviation, flagged = _consistency_deviation(
                lane_average, session_mean_awarded
            )
            cells.append(
                ConsistencyCell(
                    ta_id=lane.ta_id,
                    ta_full_name=lane.ta.full_name,
                    lane_id=lane.id,
                    lane_order=lane.lane_order,
                    evaluation_count=len(values),
                    average_awarded_percent=_float_or_none(
                        _round_fraction(lane_average)
                        if lane_average is not None
                        else None
                    ),
                    deviation_percentage_points=deviation,
                    flagged=flagged,
                )
            )
        criteria_consistency.append(
            CriterionConsistency(
                criterion_id=criterion.id,
                title=criterion.title,
                max_score=float(criterion.max_score),
                weight_percent=float(criterion.weight_percent),
                display_order=criterion.display_order,
                session_mean_awarded_percent=_float_or_none(
                    _round_fraction(session_mean_awarded)
                    if session_mean_awarded is not None
                    else None
                ),
                by_ta=cells,
            )
        )

    return TAConsistencyViewRead(
        session_id=session.id,
        status=SessionStatus(session.status),
        informational_only=True,
        note=ANALYTICS_NOTE,
        threshold_percentage_points=float(
            CONSISTENCY_THRESHOLD_PERCENTAGE_POINTS
        ),
        session_mean_final_score=_float_or_none(
            _round_fraction(session_mean_final)
            if session_mean_final is not None
            else None
        ),
        overall_by_ta=overall_by_ta,
        criteria=criteria_consistency,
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
    if Role(user.role) != Role.INSTRUCTOR:
        raise AppError(403, "forbidden", "Instructor access is required.")
    session = _get_owned_session(db, session_id, user)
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
