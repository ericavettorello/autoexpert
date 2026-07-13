"""Add cases.damage_analysis_snapshot for repeat-analysis diff."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "008_damage_snapshot"
down_revision = "007_qdocx"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "cases",
        sa.Column("damage_analysis_snapshot", JSONB, nullable=True),
    )


def downgrade() -> None:
    op.drop_column("cases", "damage_analysis_snapshot")
