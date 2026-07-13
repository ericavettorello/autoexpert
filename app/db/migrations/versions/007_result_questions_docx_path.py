"""add result_questions_docx_path for Q1+Q2-only export

Revision ID: 007_qdocx
Revises: 006_document_doc_type
Create Date: 2026-03-23

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "007_qdocx"
down_revision: Union[str, None] = "006_document_doc_type"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "cases",
        sa.Column("result_questions_docx_path", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("cases", "result_questions_docx_path")
