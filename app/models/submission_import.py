from __future__ import annotations

from datetime import datetime
from enum import Enum

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.mixins import TimestampMixin


class SubmissionImportOutcome(str, Enum):
    APPLIED = "applied"
    UNKNOWN_REG_NO = "unknown_reg_no"
    NOT_BOOKED = "not_booked"
    INVALID = "invalid"
    FLAGGED_FINALIZED = "flagged_finalized"


SUBMISSION_IMPORT_OUTCOME_VALUES = tuple(
    outcome.value for outcome in SubmissionImportOutcome
)


class SubmissionImport(TimestampMixin, Base):
    """Immutable audit record of one staff CSV Submission Import."""

    __tablename__ = "submission_imports"
    __table_args__ = (
        Index(
            "ix_submission_imports_session_id_created_at",
            "session_id",
            "created_at",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("evaluation_sessions.id", ondelete="CASCADE"),
        nullable=False,
    )
    uploaded_by_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    original_filename: Mapped[str | None] = mapped_column(
        String(255), nullable=True
    )

    rows: Mapped[list[SubmissionImportRow]] = relationship(
        back_populates="submission_import",
        cascade="all, delete-orphan",
        order_by="SubmissionImportRow.row_number, SubmissionImportRow.id",
    )


class SubmissionImportRow(Base):
    """One reported CSV data row outcome for a Submission Import."""

    __tablename__ = "submission_import_rows"
    __table_args__ = (
        CheckConstraint(
            "outcome IN ("
            + ", ".join(
                f"'{value}'" for value in SUBMISSION_IMPORT_OUTCOME_VALUES
            )
            + ")",
            name="ck_submission_import_rows_outcome",
        ),
        UniqueConstraint(
            "submission_import_id",
            "row_number",
            name="uq_submission_import_rows_import_row_number",
        ),
        Index(
            "ix_submission_import_rows_import_id",
            "submission_import_id",
        ),
        Index("ix_submission_import_rows_student_id", "student_id"),
        Index("ix_submission_import_rows_slot_id", "slot_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    submission_import_id: Mapped[int] = mapped_column(
        ForeignKey("submission_imports.id", ondelete="CASCADE"),
        nullable=False,
    )
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    reg_no: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    submitted_at_raw: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )
    parsed_submitted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    student_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    slot_id: Mapped[int | None] = mapped_column(
        ForeignKey("slots.id", ondelete="SET NULL"),
        nullable=True,
    )
    lane_id: Mapped[int | None] = mapped_column(
        ForeignKey("lanes.id", ondelete="SET NULL"),
        nullable=True,
    )

    submission_import: Mapped[SubmissionImport] = relationship(
        back_populates="rows"
    )
