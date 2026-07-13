from datetime import datetime
from pydantic import BaseModel, Field


class DocumentCreate(BaseModel):
    filename: str = Field(..., max_length=255)
    file_path: str = Field(..., max_length=500)
    file_type: str | None = Field(None, max_length=50)


class DocumentOut(BaseModel):
    id: int
    case_id: int
    filename: str
    file_path: str
    file_type: str | None
    doc_type: str | None = None
    status: str
    error_message: str | None = Field(default=None, description="Сообщение об ошибке обработки документа")
    uploaded_at: datetime

    class Config:
        from_attributes = True
