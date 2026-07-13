"""add case process fields (progress, error_message)

Revision ID: 002_case_process
Revises: b4b5eb8cae24
Create Date: 2026-02-23

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "002_case_process"
down_revision: Union[str, Sequence[str], None] = "b4b5eb8cae24"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("cases", sa.Column("progress", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("cases", sa.Column("error_message", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("cases", "error_message")
    op.drop_column("cases", "progress")
