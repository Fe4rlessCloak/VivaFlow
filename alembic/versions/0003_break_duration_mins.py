"""scheduled break gap duration

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-18

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "lane_breaks",
        sa.Column("duration_mins", sa.Integer(), nullable=True),
    )
    # Legacy after-slot breaks had no stored gap length; backfill a
    # conservative 5-minute pause so existing data satisfies the new shape.
    op.execute(
        "UPDATE lane_breaks SET duration_mins = 5 "
        "WHERE after_slot_number IS NOT NULL AND duration_mins IS NULL"
    )
    op.drop_constraint(
        "ck_lane_breaks_shape", "lane_breaks", type_="check"
    )
    op.create_check_constraint(
        "ck_lane_breaks_shape",
        "lane_breaks",
        "(after_slot_number IS NOT NULL "
        "AND duration_mins IS NOT NULL "
        "AND starts_at IS NULL AND ends_at IS NULL) "
        "OR (after_slot_number IS NULL "
        "AND duration_mins IS NULL "
        "AND starts_at IS NOT NULL AND ends_at IS NOT NULL "
        "AND ends_at > starts_at)",
    )
    op.create_check_constraint(
        "ck_lane_breaks_duration_mins",
        "lane_breaks",
        "duration_mins IS NULL OR duration_mins >= 1",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_lane_breaks_duration_mins", "lane_breaks", type_="check"
    )
    op.drop_constraint(
        "ck_lane_breaks_shape", "lane_breaks", type_="check"
    )
    op.create_check_constraint(
        "ck_lane_breaks_shape",
        "lane_breaks",
        "(after_slot_number IS NOT NULL "
        "AND starts_at IS NULL AND ends_at IS NULL) "
        "OR (after_slot_number IS NULL "
        "AND starts_at IS NOT NULL AND ends_at IS NOT NULL "
        "AND ends_at > starts_at)",
    )
    op.drop_column("lane_breaks", "duration_mins")
