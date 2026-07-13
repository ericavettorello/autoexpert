"""add documents.doc_type

Revision ID: 006_document_doc_type
Revises: 005_users_auth
Create Date: 2026-03-18
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = "006_document_doc_type"
down_revision: Union[str, Sequence[str], None] = "005_users_auth"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("doc_type", sa.String(length=50), nullable=True))


def downgrade() -> None:
    op.drop_column("documents", "doc_type")

