from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
import uuid

from app.api.deps import get_case_for_current_user, get_current_active_user, get_db, is_admin
from app.db.case_pk import allocate_next_case_id
from app.models.case import Case
from app.models.user import User
from app.schemas.case import CaseListItemOut, CaseOut

router = APIRouter(prefix="/cases", tags=["Cases"])


@router.get("", response_model=list[CaseListItemOut])
def get_cases(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Архив дел: эксперт видит только свои, администратор — все. Сортировка: сначала новые по дате."""
    stmt = select(Case).order_by(Case.created_at.desc())
    if not is_admin(current_user):
        stmt = stmt.where(Case.created_by == current_user.id)
    cases = db.execute(stmt).scalars().all()
    return list(cases)


def generate_case_number() -> str:
    return f"AUTO-{uuid.uuid4().hex[:10].upper()}"


@router.post("", response_model=CaseOut)
def create_case(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Создать дело для текущего пользователя. Тело не требуется, created_by из JWT."""
    new_case = Case(
        id=allocate_next_case_id(db),
        case_number=generate_case_number(),
        status="NEW",
        created_by=current_user.id,
        created_at=datetime.now(timezone.utc).replace(tzinfo=None),
        updated_at=datetime.now(timezone.utc).replace(tzinfo=None),
    )
    try:
        db.add(new_case)
        db.commit()
        db.refresh(new_case)
        return new_case
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Database error (e.g. duplicate case_number).")


@router.get("/{case_id}", response_model=CaseOut)
def get_case(case: Case = Depends(get_case_for_current_user)):
    """Карточка дела. Доступно только владельцу."""
    return case
