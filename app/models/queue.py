from __future__ import annotations

from datetime import datetime
from enum import Enum

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class QueueEventType(str, Enum):
    CHECK_IN = "check_in"
    START = "start"
    COMPLETE = "complete"
    NO_SHOW_AUTO = "no_show_auto"
    NO_SHOW_MANUAL = "no_show_manual"
    REQUEUE = "requeue"
    REINSTATE = "reinstate"
    LIVE_BREAK_START = "live_break_start"
    LIVE_BREAK_END = "live_break_end"
    LIVE_BREAK_CANCEL = "live_break_cancel"
    MANUAL_OVERRIDE = "manual_override"


QUEUE_EVENT_TYPE_VALUES = tuple(event_type.value for event_type in QueueEventType)


class QueueEvent(Base):
    """Append-only audit record for a Lane/Slot queue transition.

    There is intentionally no ``updated_at`` column and no API route to
    update or delete rows.
    """

    __tablename__ = "queue_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ("
            + ", ".join(f"'{value}'" for value in QUEUE_EVENT_TYPE_VALUES)
            + ")",
            name="ck_queue_events_event_type",
        ),
        Index("ix_queue_events_lane_id_created_at", "lane_id", "created_at"),
        Index("ix_queue_events_slot_id_created_at", "slot_id", "created_at"),
        Index(
            "ix_queue_events_session_id_created_at",
            "session_id",
            "created_at",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("evaluation_sessions.id", ondelete="CASCADE"),
        nullable=False,
    )
    lane_id: Mapped[int] = mapped_column(
        ForeignKey("lanes.id", ondelete="CASCADE"),
        nullable=False,
    )
    slot_id: Mapped[int | None] = mapped_column(
        ForeignKey("slots.id", ondelete="SET NULL"),
        nullable=True,
    )
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    actor_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    delta_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
