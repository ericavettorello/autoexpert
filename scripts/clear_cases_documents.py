"""
Очистка таблиц cases и documents от данных.

Локально (из корня проекта):
  python scripts/clear_cases_documents.py

Через Docker (БД в контейнере — использовать этот вариант):
  docker compose exec api python scripts/clear_cases_documents.py
"""
import sys
from pathlib import Path

# корень проекта в PYTHONPATH
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import delete

from app.db.session import SessionLocal
from app.models.document import Document
from app.models.case import Case


def main() -> None:
    db = SessionLocal()
    try:
        db.execute(delete(Document))
        db.execute(delete(Case))
        db.commit()
        print("Tables documents and cases cleared.")
    except Exception as e:
        db.rollback()
        print("Error:", e)
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
