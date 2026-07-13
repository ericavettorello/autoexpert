"""Endpoint для приёма логов с frontend (ошибки, предупреждения)."""
from fastapi import APIRouter

from app.core.logger import get_logger
from app.schemas.log import FrontendLogIn

router = APIRouter(prefix="/logs", tags=["Logs"])
logger = get_logger("app.frontend")


@router.post("", status_code=204)
def post_frontend_log(payload: FrontendLogIn) -> None:
    """
    Принять сообщение с frontend и записать в autoexpert.log.
    Не возвращает тело ответа (204 No Content).
    """
    level = (payload.level or "ERROR").upper()
    context_str = ""
    if payload.context:
        context_str = " | " + " | ".join(f"{k}={v}" for k, v in payload.context.items())
    log_message = f"[FRONTEND] {payload.message}{context_str}"
    if level == "WARN" or level == "WARNING":
        logger.warning(log_message)
    elif level == "INFO":
        logger.info(log_message)
    else:
        logger.error(log_message)
