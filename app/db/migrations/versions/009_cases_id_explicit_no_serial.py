"""cases.id: убрать SERIAL, id назначается приложением (max+1).

Revision ID: 009_case_id_explicit
Revises: 008_damage_snapshot
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "009_case_id_explicit"
down_revision = "008_damage_snapshot"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    if conn.dialect.name != "postgresql":
        return
    seq = conn.execute(
        sa.text("SELECT pg_get_serial_sequence('public.cases', 'id')")
    ).scalar()
    if not seq:
        return
    op.execute(sa.text("ALTER TABLE public.cases ALTER COLUMN id DROP DEFAULT"))
    op.execute(sa.text(f"DROP SEQUENCE IF EXISTS {seq} CASCADE"))


def downgrade() -> None:
    conn = op.get_bind()
    if conn.dialect.name != "postgresql":
        return
    op.execute(sa.text("CREATE SEQUENCE IF NOT EXISTS cases_id_seq AS integer"))
    op.execute(
        sa.text(
            "SELECT setval('cases_id_seq', COALESCE((SELECT MAX(id) FROM public.cases), 1))"
        )
    )
    op.execute(
        sa.text(
            "ALTER TABLE public.cases "
            "ALTER COLUMN id SET DEFAULT nextval('public.cases_id_seq')"
        )
    )
    op.execute(sa.text("ALTER SEQUENCE public.cases_id_seq OWNED BY public.cases.id"))
