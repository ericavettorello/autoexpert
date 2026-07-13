from typing import Any, Optional

from pydantic import BaseModel, Field


class CaseLogOut(BaseModel):
    """Строка лога по делу для API GET /cases/{case_id}/logs."""

    timestamp: str = Field(..., description="Время в формате ISO-like (YYYY-MM-DDTHH:MM:SS)")
    level: str = Field(..., description="Уровень: INFO, WARNING, ERROR, DEBUG")
    message: str = Field(..., description="Текст сообщения")


class FrontendLogIn(BaseModel):
    """Тело запроса для записи лога с frontend (ошибки, предупреждения)."""

    message: str = Field(..., description="Текст сообщения об ошибке или предупреждения")
    level: str = Field(default="ERROR", description="Уровень: ERROR, WARN, INFO")
    context: Optional[dict[str, Any]] = Field(
        default=None,
        description="Доп. контекст: url, stack, response status и т.д.",
    )
