"""Deterministic rubric-score arithmetic.

All finalization math uses ``Decimal`` with ``ROUND_HALF_UP`` and quantizes
to two decimal places. Late Penalty tiers are selected from the Slot's
Submission Import timestamp against the Evaluation Session's Submission Deadline.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP

TWO_DECIMAL_PLACES = Decimal("0.01")
ZERO = Decimal("0")
HUNDRED = Decimal("100")


@dataclass(frozen=True)
class WeightedCriterionScore:
    """One Rubric Criterion's awarded score, maximum, and weight."""

    awarded_score: Decimal
    max_score: Decimal
    weight_percent: Decimal


def round_score(value: Decimal) -> Decimal:
    return value.quantize(TWO_DECIMAL_PLACES, rounding=ROUND_HALF_UP)


def compute_weighted_raw_score(
    scores: list[WeightedCriterionScore],
) -> Decimal:
    """Compute ``round(sum((awarded / max) * weight), 2)`` out of 100."""
    total = sum(
        (
            (score.awarded_score / score.max_score) * score.weight_percent
            for score in scores
        ),
        ZERO,
    )
    return round_score(total)


def select_late_penalty_percent(
    *,
    submission_time: datetime | None,
    submission_deadline: datetime | None,
    penalty_tiers: list[dict] | None,
) -> Decimal:
    """Pick the Late Penalty percentage for a Slot's submission timestamp.

    Missing timestamp, missing deadline, no tiers, or a submission on/before
    the deadline yields 0%. Otherwise lateness uses whole minutes floored from
    the exact UTC interval, and the tier with the greatest
    ``min_late_minutes <= lateness_minutes`` wins.
    """
    if (
        submission_time is None
        or submission_deadline is None
        or not penalty_tiers
    ):
        return ZERO
    if submission_time <= submission_deadline:
        return ZERO
    lateness_minutes = int(
        (submission_time - submission_deadline).total_seconds() // 60
    )
    best_threshold: int | None = None
    best_percent = ZERO
    for tier in penalty_tiers:
        threshold = int(tier["min_late_minutes"])
        if threshold > lateness_minutes:
            continue
        if best_threshold is None or threshold > best_threshold:
            best_threshold = threshold
            best_percent = Decimal(str(tier["penalty_percent"]))
    return best_percent


def compute_final_score(
    raw_weighted_score: Decimal, penalty_percent: Decimal
) -> Decimal:
    """Apply a percentage Late Penalty to the raw weighted score, floor 0."""
    if penalty_percent < ZERO:
        penalty_percent = ZERO
    if penalty_percent > HUNDRED:
        penalty_percent = HUNDRED
    final = raw_weighted_score * (Decimal("1") - penalty_percent / HUNDRED)
    if final < ZERO:
        final = ZERO
    return round_score(final)
