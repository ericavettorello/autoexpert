from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_case_for_current_user, get_db
from app.core.logger import get_logger
from app.models.case import Case
from app.tasks.case_tasks import process_case

router = APIRouter(prefix="/cases", tags=["Cases"])
logger = get_logger("app.process")


@router.post("/{case_id}/process")
def start_processing(
    case: Case = Depends(get_case_for_current_user),
    db: Session = Depends(get_db),
):
    """
    Ставит дело в очередь на обработку (Celery).
    Жизненный цикл: NEW/FAILED → QUEUED → PROCESSING → DONE/FAILED.
    Повторная постановка запрещена, если дело уже QUEUED, PROCESSING или DONE.
    """
    if case.status in ("QUEUED", "PROCESSING"):
        raise HTTPException(
            status_code=409,
            detail="Case is already queued or processing",
        )
    if case.status == "DONE":
        raise HTTPException(
            status_code=409,
            detail="Case is already processed",
        )

    case.status = "QUEUED"
    case.progress = 0
    case.error_message = None
    db.commit()

    logger.info(f"[case_id={case.id}] Постановка дела в очередь на обработку")
    task = process_case.delay(case.id)
    return {"status": "QUEUED", "case_id": case.id, "task_id": task.id}
