"""Эндпоинты результата и экспорта по делу: GET result, GET export/docx."""
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from app.api.deps import get_case_for_current_user
from app.core.config import settings
from app.models.case import Case
from app.schemas.case import CaseResultOut

router = APIRouter(prefix="/cases", tags=["Results"])


def _resolve_storage_path(relative_or_abs: str) -> Path:
    path = Path(relative_or_abs)
    if not path.is_absolute():
        path = Path(settings.STORAGE_DIR) / path
    return path


@router.get("/{case_id}/result", response_model=CaseResultOut)
def get_case_result(case: Case = Depends(get_case_for_current_user)):
    """Статус, прогресс и результат обработки (result_json, result_summary, пути экспорта)."""
    return CaseResultOut(
        case_id=case.id,
        status=case.status,
        progress=case.progress,
        result_summary=case.result_summary,
        result_json=case.result_json,
        error_message=case.error_message,
        result_docx_path=case.result_docx_path,
        result_questions_docx_path=case.result_questions_docx_path,
    )


@router.get("/{case_id}/export/docx")
def export_case_docx(case: Case = Depends(get_case_for_current_user)):
    """Скачать итоговый docx по делу."""
    if not case.result_docx_path:
        raise HTTPException(
            status_code=404,
            detail="Export not ready. Run processing first.",
        )
    path = _resolve_storage_path(case.result_docx_path)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Export file not found on disk.")
    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename=path.name,
    )


@router.get("/{case_id}/export/questions-docx")
def export_case_questions_docx(case: Case = Depends(get_case_for_current_user)):
    """Скачать DOCX только с ответами по вопросам 1 и 2 (отдельный обязательный файл)."""
    rel = case.result_questions_docx_path
    if not rel:
        raise HTTPException(
            status_code=404,
            detail="Файл ответов по вопросам 1–2 не готов. Запустите обработку дела до статуса «Готово».",
        )
    path = _resolve_storage_path(rel)
    if not path.is_file():
        raise HTTPException(
            status_code=404,
            detail="Файл ответов по вопросам 1–2 не найден на диске (проверьте storage).",
        )
    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename=path.name,
    )
