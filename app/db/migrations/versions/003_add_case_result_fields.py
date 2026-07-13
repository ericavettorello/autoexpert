"""add case result fields (result_json, result_docx_path, result_summary)

Revision ID: 003_case_result
Revises: 91ce30daca15
Create Date: 2026-03-01

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


revision: str = "003_case_result"
down_revision: Union[str, Sequence[str], None] = "91ce30daca15"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("cases", sa.Column("result_json", JSONB, nullable=True))
    op.add_column("cases", sa.Column("result_docx_path", sa.Text(), nullable=True))
    op.add_column("cases", sa.Column("result_summary", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("cases", "result_summary")
    op.drop_column("cases", "result_docx_path")
    op.drop_column("cases", "result_json")
