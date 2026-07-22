"""Таблица соответствий PII для обезличивания перед внешним ИИ.

Revision ID: 010_case_pii_mappings
Revises: 009_case_id_explicit
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "010_case_pii_mappings"
down_revision = "009_case_id_explicit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "case_pii_mappings",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("case_id", sa.Integer(), nullable=False),
        sa.Column("placeholder", sa.String(length=128), nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("encrypted_original_value", sa.Text(), nullable=False),
        sa.Column("value_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=False),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("case_id", "placeholder", name="uq_case_pii_placeholder"),
        sa.UniqueConstraint(
            "case_id", "entity_type", "value_hash", name="uq_case_pii_value_hash"
        ),
    )
    op.create_index(
        "ix_case_pii_mappings_case_id", "case_pii_mappings", ["case_id"], unique=False
    )
    op.create_index(
        "ix_case_pii_mappings_entity_type",
        "case_pii_mappings",
        ["entity_type"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_case_pii_mappings_entity_type", table_name="case_pii_mappings")
    op.drop_index("ix_case_pii_mappings_case_id", table_name="case_pii_mappings")
    op.drop_table("case_pii_mappings")
