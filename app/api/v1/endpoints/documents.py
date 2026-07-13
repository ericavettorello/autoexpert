from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_case_for_current_user
from app.models.case import Case
from app.models.document import Document
from app.schemas.document import DocumentCreate, DocumentOut

router = APIRouter(prefix="/cases/{case_id}/documents", tags=["Documents"])


@router.post("", response_model=DocumentOut)
def create_document(
    payload: DocumentCreate,
    db: Session = Depends(get_db),
    case: Case = Depends(get_case_for_current_user),
):
    doc = Document(
        case_id=case.id,
        filename=payload.filename,
        file_path=payload.file_path,
        file_type=payload.file_type,
        status="uploaded",
    )

    db.add(doc)
    db.commit()
    db.refresh(doc)
    return doc


@router.get("", response_model=list[DocumentOut])
def list_documents(
    db: Session = Depends(get_db),
    case: Case = Depends(get_case_for_current_user),
):
    # SQLAlchemy 2: .all() без scalars() возвращает Row — не Document; сериализация в DocumentOut давала 500.
    result = db.execute(
        select(Document).where(Document.case_id == case.id).order_by(Document.id.desc())
    )
    return list(result.scalars().all())
