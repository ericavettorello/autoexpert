from pathlib import Path
from typing import List

from fastapi import APIRouter, Depends, UploadFile, File, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_case_for_current_user, get_db
from app.core.config import settings
from app.core.logger import get_logger
from app.models.case import Case
from app.models.document import Document
from app.schemas.document import DocumentOut

router = APIRouter(prefix="/cases/{case_id}/files", tags=["Files"])
logger = get_logger("app.files")


def _safe_filename(name: str) -> str:
    # минимальная защита от странных имён/путей
    name = name.replace("\\", "_").replace("/", "_").strip()
    return name or "file"


@router.post("", response_model=List[DocumentOut])
def upload_files(
    files: List[UploadFile] = File(...),
    db: Session = Depends(get_db),
    case: Case = Depends(get_case_for_current_user),
):
    if not files:
        raise HTTPException(status_code=400, detail="No files provided")

    logger.info(f"[case_id={case.id}] Загрузка файлов: {len(files)} шт.")
    base_dir = Path(settings.STORAGE_DIR) / "cases" / str(case.id)
    base_dir.mkdir(parents=True, exist_ok=True)

    created_docs: List[Document] = []

    try:
        for f in files:
            original_name = _safe_filename(f.filename or "file")
            target_path = base_dir / original_name

            # если файл с таким именем уже есть — добавим суффикс
            if target_path.exists():
                stem = target_path.stem
                suffix = target_path.suffix
                i = 2
                while True:
                    candidate = base_dir / f"{stem}_{i}{suffix}"
                    if not candidate.exists():
                        target_path = candidate
                        break
                    i += 1

            # 3) сохраняем файл на диск (синхронно — ок для старта)
            with open(target_path, "wb") as out:
                out.write(f.file.read())

            # 4) определяем тип (по расширению, пока достаточно)
            ext = (target_path.suffix or "").lstrip(".").lower() or None

            doc = Document(
                case_id=case.id,
                filename=target_path.name,
                file_path=str(target_path).replace("\\", "/"),
                file_type=ext,
                status="uploaded",
            )
            db.add(doc)
            created_docs.append(doc)

        db.commit()

        # refresh чтобы вернуть id/даты
        for d in created_docs:
            db.refresh(d)

        logger.info(f"[case_id={case.id}] Загружено файлов: {len(created_docs)}")
        return created_docs

    except Exception as e:
        db.rollback()
        logger.error(f"[case_id={case.id}] Ошибка загрузки файлов: {e}")
        raise HTTPException(status_code=500, detail=f"Upload failed: {e}")
