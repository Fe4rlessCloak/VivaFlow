"""Stable domain errors for live queue transitions."""

from __future__ import annotations

from app.core.errors import AppError


def slot_not_waiting() -> AppError:
    return AppError(
        409,
        "slot_not_waiting",
        "Slot is not waiting for Check-in.",
    )


def slot_not_checked_in() -> AppError:
    return AppError(
        409,
        "slot_not_checked_in",
        "The Slot's student is not checked in.",
    )


def slot_not_next(blocking_slot_id: int) -> AppError:
    return AppError(
        409,
        "slot_not_next",
        "Slot is not the next unresolved Slot in the Lane queue.",
        details={"blocking_slot_id": blocking_slot_id},
    )


def slot_in_progress(blocking_slot_id: int) -> AppError:
    return AppError(
        409,
        "slot_in_progress",
        "A Slot is already in progress in this Lane.",
        details={"slot_id": blocking_slot_id},
    )


def slot_not_in_progress() -> AppError:
    return AppError(
        409,
        "slot_not_in_progress",
        "Slot is not in progress.",
    )


def slot_not_markable_no_show() -> AppError:
    return AppError(
        409,
        "slot_not_markable_no_show",
        "Only a waiting or checked-in Slot can be marked No-show.",
    )
