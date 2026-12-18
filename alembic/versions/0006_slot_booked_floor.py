"""slot booked floor start

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-18

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "slots",
        sa.Column(
            "booked_floor_start",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )
    op.execute(
        "UPDATE slots SET booked_floor_start = scheduled_start "
        "WHERE booked_floor_start IS NULL"
    )
    op.alter_column("slots", "booked_floor_start", nullable=False)


def downgrade() -> None:
    op.drop_column("slots", "booked_floor_start")
