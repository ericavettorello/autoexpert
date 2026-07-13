"""Эндпоинт логов по делу: GET /cases/{case_id}/logs."""
from pathlib import Path
from typing import List

from fastapi import APIRouter, Depends

from app.api.deps import get_case_for_current_user
from app.core.logger import LOG_FILE
from app.models.case import Case
from app.schemas.log import CaseLogOut

router = APIRouter(prefix="/cases", tags=["Case logs"])

# Формат: "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
# asctime по умолчанию: "2026-03-18 18:10:22,123". В message может быть " | " — делим с maxsplit.
def _parse_log_line(line: str) -> tuple[str, str, str] | None:
    parts = line.strip().split(" | ", 3)
    if len(parts) < 4:
        return None
    asctime, levelname, _name, message = parts
    # Нормализуем timestamp в ISO-like: "2026-03-18 18:10:22,123" -> "2026-03-18T18:10:22"
    ts = asctime.replace(" ", "T", 1)
    if "," in ts:
        ts = ts.split(",")[0]
    return (ts, levelname, message)


@router.get("/{case_id}/logs", response_model=List[CaseLogOut])
def get_case_logs(case: Case = Depends(get_case_for_current_user)) -> List[CaseLogOut]:
    """
    Логи обработки дела. Возвращает только строки, содержащие [case_id={case_id}].
    Если файл логов не найден — пустой список.
    """
    marker = f"[case_id={case.id}]"
    result: List[CaseLogOut] = []
    path = Path(LOG_FILE)
    if not path.is_file():
        return result
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if marker not in line:
                    continue
                parsed = _parse_log_line(line)
                if parsed:
                    ts, level, msg = parsed
                    result.append(CaseLogOut(timestamp=ts, level=level, message=msg))
    except OSError:
        return []
    return result
