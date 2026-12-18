from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import Enum

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.mixins import TimestampMixin
from app.models.user import User


class SessionStatus(str, Enum):
    DRAFT = "draft"
    OPEN = "open"
    ACTIVE = "active"
    COMPLETED = "completed"


class BreakType(str, Enum):
    SCHEDULED = "scheduled"
    LIVE = "live"


class LiveBreakStatus(str, Enum):
    PENDING = "pending"
    ACTIVE = "active"
    ENDED = "ended"
    CANCELLED = "cancelled"


LIVE_BREAK_STATUS_VALUES = tuple(status.value for status in LiveBreakStatus)


class SlotStatus(str, Enum):
    OPEN = "open"
    WAITING = "waiting"
    CHECKED_IN = "checked_in"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    NO_SHOW = "no_show"


UNRESOLVED_SLOT_STATUS_VALUES = (
    SlotStatus.WAITING.value,
    SlotStatus.CHECKED_IN.value,
    SlotStatus.IN_PROGRESS.value,
)
TERMINAL_SLOT_STATUS_VALUES = (
    SlotStatus.COMPLETED.value,
    SlotStatus.NO_SHOW.value,
)


class EvaluationSession(TimestampMixin, Base):
    __tablename__ = "evaluation_sessions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'open', 'active', 'completed')",
            name="ck_evaluation_sessions_status",
        ),
        CheckConstraint(
            "end_time > start_time",
            name="ck_evaluation_sessions_window",
        ),
        CheckConstraint(
            "slot_duration_mins > 0",
            name="ck_evaluation_sessions_slot_duration",
        ),
        CheckConstraint(
            "grace_minutes >= 0",
            name="ck_evaluation_sessions_grace_minutes",
        ),
        CheckConstraint(
            "requeue_window >= 0",
            name="ck_evaluation_sessions_requeue_window",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instructor_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    course_code: Mapped[str] = mapped_column(String(64), nullable=False)
    start_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    end_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    slot_duration_mins: Mapped[int] = mapped_column(Integer, nullable=False)
    grace_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    requeue_window: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    submission_deadline: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    penalty_tiers: Mapped[list[dict]] = mapped_column(
        "penalty_rule_json",
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=SessionStatus.DRAFT.value,
        server_default=SessionStatus.DRAFT.value,
    )
    timezone: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="Asia/Karachi",
        server_default="Asia/Karachi",
    )

    rubric_criteria: Mapped[list[RubricCriterion]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="RubricCriterion.display_order, RubricCriterion.id",
    )
    lanes: Mapped[list[Lane]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="Lane.lane_order, Lane.id",
    )
    slots: Mapped[list[Slot]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="Slot.lane_id, Slot.slot_number",
    )

    @property
    def status_enum(self) -> SessionStatus:
        return SessionStatus(self.status)

    @property
    def rubric_weight_total(self) -> Decimal:
        return sum(
            (criterion.weight_percent for criterion in self.rubric_criteria),
            Decimal("0"),
        )


class RubricCriterion(TimestampMixin, Base):
    __tablename__ = "rubric_criteria"
    __table_args__ = (
        CheckConstraint("max_score > 0", name="ck_rubric_criteria_max_score"),
        CheckConstraint(
            "weight_percent > 0 AND weight_percent <= 100",
            name="ck_rubric_criteria_weight_percent",
        ),
        CheckConstraint(
            "display_order >= 1", name="ck_rubric_criteria_display_order"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("evaluation_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    max_score: Mapped[Decimal] = mapped_column(Numeric(8, 2), nullable=False)
    weight_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    display_order: Mapped[int] = mapped_column(Integer, nullable=False)

    session: Mapped[EvaluationSession] = relationship(back_populates="rubric_criteria")


class Lane(TimestampMixin, Base):
    __tablename__ = "lanes"
    __table_args__ = (
        UniqueConstraint("session_id", "ta_id", name="uq_lanes_session_ta"),
        UniqueConstraint(
            "session_id", "lane_order", name="uq_lanes_session_lane_order"
        ),
        CheckConstraint("lane_order >= 1", name="ck_lanes_lane_order"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("evaluation_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    ta_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    lane_order: Mapped[int] = mapped_column(Integer, nullable=False)

    session: Mapped[EvaluationSession] = relationship(back_populates="lanes")
    ta: Mapped[User] = relationship(foreign_keys=[ta_id])
    breaks: Mapped[list[LaneBreak]] = relationship(
        back_populates="lane",
        cascade="all, delete-orphan",
        order_by="LaneBreak.id",
    )
    slots: Mapped[list[Slot]] = relationship(
        back_populates="lane",
        order_by="Slot.slot_number",
    )

    @property
    def scheduled_breaks(self) -> list[LaneBreak]:
        return [
            lane_break
            for lane_break in self.breaks
            if lane_break.break_type == BreakType.SCHEDULED.value
        ]


class LaneBreak(TimestampMixin, Base):
    __tablename__ = "lane_breaks"
    __table_args__ = (
        CheckConstraint(
            "break_type IN ('scheduled', 'live')",
            name="ck_lane_breaks_break_type",
        ),
        CheckConstraint(
            "after_slot_number IS NULL OR after_slot_number >= 1",
            name="ck_lane_breaks_after_slot_number",
        ),
        CheckConstraint(
            "(break_type = 'scheduled' AND ("
            "(after_slot_number IS NOT NULL "
            "AND duration_mins IS NOT NULL "
            "AND starts_at IS NULL AND ends_at IS NULL) "
            "OR (after_slot_number IS NULL "
            "AND duration_mins IS NULL "
            "AND starts_at IS NOT NULL AND ends_at IS NOT NULL "
            "AND ends_at > starts_at))) "
            "OR (break_type = 'live' "
            "AND after_slot_number IS NULL "
            "AND duration_mins IS NOT NULL "
            "AND ((status = 'pending' "
            "AND starts_at IS NULL AND ends_at IS NULL) "
            "OR (status = 'active' "
            "AND starts_at IS NOT NULL AND ends_at IS NOT NULL "
            "AND ends_at > starts_at) "
            "OR (status = 'ended' "
            "AND starts_at IS NOT NULL AND ends_at IS NOT NULL "
            "AND ends_at >= starts_at) "
            "OR (status = 'cancelled' "
            "AND ((starts_at IS NULL AND ends_at IS NULL) "
            "OR (starts_at IS NOT NULL AND ends_at IS NOT NULL "
            "AND ends_at >= starts_at)))))",
            name="ck_lane_breaks_shape",
        ),
        CheckConstraint(
            "(break_type = 'scheduled' "
            "AND status IS NULL AND actor_id IS NULL) "
            "OR (break_type = 'live' "
            "AND status IN ("
            + ", ".join(
                f"'{value}'" for value in LIVE_BREAK_STATUS_VALUES
            )
            + ") "
            "AND actor_id IS NOT NULL)",
            name="ck_lane_breaks_live_status",
        ),
        CheckConstraint(
            "duration_mins IS NULL OR duration_mins >= 1",
            name="ck_lane_breaks_duration_mins",
        ),
        Index(
            "uq_lane_breaks_one_open_live",
            "lane_id",
            unique=True,
            postgresql_where=text(
                "break_type = 'live' AND status IN ('pending', 'active')"
            ),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lane_id: Mapped[int] = mapped_column(
        ForeignKey("lanes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    break_type: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=BreakType.SCHEDULED.value,
        server_default=BreakType.SCHEDULED.value,
    )
    after_slot_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_mins: Mapped[int | None] = mapped_column(Integer, nullable=True)
    starts_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    ends_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    actor_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)

    lane: Mapped[Lane] = relationship(back_populates="breaks")

    @property
    def status_enum(self) -> LiveBreakStatus | None:
        return LiveBreakStatus(self.status) if self.status is not None else None


class Slot(TimestampMixin, Base):
    __tablename__ = "slots"
    __table_args__ = (
        CheckConstraint(
            "status IN ('open', 'waiting', 'checked_in', 'in_progress', "
            "'completed', 'no_show')",
            name="ck_slots_status",
        ),
        CheckConstraint("slot_number >= 1", name="ck_slots_slot_number"),
        CheckConstraint(
            "queue_position >= 1", name="ck_slots_queue_position"
        ),
        CheckConstraint("requeue_count >= 0", name="ck_slots_requeue_count"),
        UniqueConstraint(
            "lane_id", "slot_number", name="uq_slots_lane_slot_number"
        ),
        Index(
            "ix_slots_session_id_lane_id_status",
            "session_id",
            "lane_id",
            "status",
        ),
        Index(
            "ix_slots_lane_id_queue_position", "lane_id", "queue_position"
        ),
        Index("ix_slots_student_id", "student_id"),
        Index(
            "uq_slots_session_student",
            "session_id",
            "student_id",
            unique=True,
            postgresql_where=text("student_id IS NOT NULL"),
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
    student_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    slot_number: Mapped[int] = mapped_column(Integer, nullable=False)
    queue_position: Mapped[int] = mapped_column(Integer, nullable=False)
    scheduled_start: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    booked_floor_start: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    estimated_start: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    check_in_time: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    submission_time: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    actual_start: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    actual_end: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=SlotStatus.OPEN.value,
        server_default=SlotStatus.OPEN.value,
    )
    requeue_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    session: Mapped[EvaluationSession] = relationship(back_populates="slots")
    lane: Mapped[Lane] = relationship(back_populates="slots")
    student: Mapped[User | None] = relationship(foreign_keys=[student_id])

    @property
    def status_enum(self) -> SlotStatus:
        return SlotStatus(self.status)
