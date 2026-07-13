from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class CaseCreate(BaseModel):
    pass


class CaseListItemOut(BaseModel):
    """Элемент списка дел для GET /cases (архив дел)."""
    id: int
    case_number: str
    status: str
    progress: int
    result_summary: Optional[str] = None
    created_at: datetime
    result_docx_path: Optional[str] = None
    result_questions_docx_path: Optional[str] = None

    class Config:
        from_attributes = True


class CaseOut(BaseModel):
    id: int
    case_number: str
    status: str
    progress: int
    error_message: Optional[str] = None
    result_json: Optional[dict[str, Any]] = None
    result_docx_path: Optional[str] = None
    result_questions_docx_path: Optional[str] = None
    result_summary: Optional[str] = None
    created_by: int
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class CaseResultOut(BaseModel):
    """Ответ GET /cases/{id}/result: статус, прогресс и результат обработки."""
    case_id: int
    status: str
    progress: int
    result_summary: Optional[str] = None
    result_json: Optional[dict[str, Any]] = None
    error_message: Optional[str] = None
    result_docx_path: Optional[str] = None
    result_questions_docx_path: Optional[str] = None

    class Config:
        from_attributes = True
