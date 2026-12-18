"""Deterministic rubric-score arithmetic.

All finalization math uses ``Decimal`` with ``ROUND_HALF_UP`` and quantizes
to two decimal places. Late Penalty selection/computation (Submission Import
workflow) plugs in as the ``penalty_percent`` passed to
``compute_final_score``.
"""

from decimal import Decimal, ROUND_HALF_UP

TWO_DECIMAL_PLACES = Decimal("0.01")
ZERO = Decimal("0")
HUNDRED = Decimal("100")


def round_score(value: Decimal) -> Decimal:
    return value.quantize(TWO_DECIMAL_PLACES, rounding=ROUND_HALF_UP)


def quantize_awarded_score(value: Decimal) -> Decimal:
    return round_score(value)


def compute_weighted_raw_score(
    scores: list[tuple[Decimal, Decimal, Decimal]],
) -> Decimal:
    """Compute ``round(sum((awarded / max) * weight), 2)`` out of 100.

    Each tuple is ``(awarded_score, max_score, weight_percent)``.
    """
    total = sum(
        (
            (awarded / max_score) * weight_percent
            for awarded, max_score, weight_percent in scores
        ),
        ZERO,
    )
    return round_score(total)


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
