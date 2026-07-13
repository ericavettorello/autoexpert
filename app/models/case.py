from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.base import Base


class Case(Base):
    __tablename__ = "cases"

    # Без SERIAL: id задаётся в create_case (max+1), чтобы откат транзакции не «сжигал» номера.
    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=False)
    case_number: Mapped[str] = mapped_column(String(50), unique=True, index=True, nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)

    # NEW / UPLOADED / PROCESSING / DONE / FAILED
    status: Mapped[str] = mapped_column(String(30), nullable=False, server_default="NEW")
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # 0..100
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    # результат обработки
    result_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    result_docx_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Только ответы по вопросам 1 и 2 (обязательный отдельный файл отчёта)
    result_questions_docx_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_summary: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Снимок последнего успешного анализа (серверная диагностика, не для DOCX): комплект файлов + итоговая таблица.
    damage_analysis_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False), server_default=func.now(), onupdate=func.now(), nullable=False
    )
