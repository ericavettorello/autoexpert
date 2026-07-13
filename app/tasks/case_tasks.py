from app.core.celery_app import celery_app
from app.db.session import SessionLocal
from app.models.user import User  # noqa: F401 — регистрация таблицы users в метаданных (FK cases.created_by)
from app.services.case_processing import process_case_sync


@celery_app.task(name="process_case")
def process_case(case_id: int) -> None:
    """Фоновая задача: обработка дела. Создаёт свою сессию БД."""
    db = SessionLocal()
    try:
        process_case_sync(db, case_id)
    finally:
        db.close()
