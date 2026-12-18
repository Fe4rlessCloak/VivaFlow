"""live breaks on lane_breaks

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-18

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

LIVE_BREAK_STATUS_VALUES = ("pending", "active", "ended", "cancelled")

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "lane_breaks",
        sa.Column("status", sa.String(length=20), nullable=True),
    )
    op.add_column(
        "lane_breaks",
        sa.Column("actor_id", sa.Integer(), nullable=True),
    )
    op.add_column(
        "lane_breaks",
        sa.Column("note", sa.String(length=500), nullable=True),
    )
    op.create_foreign_key(
        "fk_lane_breaks_actor_id_users",
        "lane_breaks",
        "users",
        ["actor_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.drop_constraint("ck_lane_breaks_shape", "lane_breaks", type_="check")
    op.create_check_constraint(
        "ck_lane_breaks_shape",
        "lane_breaks",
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
    )
    op.create_check_constraint(
        "ck_lane_breaks_live_status",
        "lane_breaks",
        "(break_type = 'scheduled' "
        "AND status IS NULL AND actor_id IS NULL) "
        "OR (break_type = 'live' "
        "AND status IN ("
        + ", ".join(f"'{value}'" for value in LIVE_BREAK_STATUS_VALUES)
        + ") "
        "AND actor_id IS NOT NULL)",
    )
    op.create_index(
        "uq_lane_breaks_one_open_live",
        "lane_breaks",
        ["lane_id"],
        unique=True,
        postgresql_where=sa.text(
            "break_type = 'live' AND status IN ('pending', 'active')"
        ),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_lane_breaks_one_open_live", table_name="lane_breaks"
    )
    op.drop_constraint(
        "ck_lane_breaks_live_status", "lane_breaks", type_="check"
    )
    op.execute("DELETE FROM lane_breaks WHERE break_type = 'live'")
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
    op.drop_constraint(
        "fk_lane_breaks_actor_id_users", "lane_breaks", type_="foreignkey"
    )
    # Columns are dropped after the check constraints that reference them.
    op.drop_column("lane_breaks", "note")
    op.drop_column("lane_breaks", "actor_id")
    op.drop_column("lane_breaks", "status")
