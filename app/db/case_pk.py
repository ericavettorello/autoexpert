"""Назначение первичного ключа дел без SERIAL: подряд max(id)+1, без дыр при rollback."""

from __future__ import annotations

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models.case import Case

# Уникальный ключ advisory lock для сериализации только вставок в cases.
_CASE_INSERT_ADVISORY_LOCK = 8_263_341_001


def allocate_next_case_id(db: Session) -> int:
    """
    Следующий id для новой строки cases.
    На PostgreSQL — pg_advisory_xact_lock: параллельные POST /cases не получат один и тот же id.
    """
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _CASE_INSERT_ADVISORY_LOCK})
    max_id = db.scalar(select(func.coalesce(func.max(Case.id), 0)))
    return int(max_id or 0) + 1
