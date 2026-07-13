import logging
import os
from pathlib import Path

# Папка логов в корне проекта (рядом с README.md), чтобы файл всегда был в одном месте
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
LOG_DIR = _PROJECT_ROOT / "logs"
LOG_DIR.mkdir(exist_ok=True)

LOG_FILE = LOG_DIR / "autoexpert.log"
_LOG_FILE_RESOLVED = str(LOG_FILE.resolve())

_FORMAT = "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
# Уровень для сторонних библиотек (celery, multipart и т.д.) — меньше мусора в логе
_ROOT_LEVEL = getattr(logging, os.environ.get("LOG_LEVEL", "INFO").upper(), logging.INFO)
# Для логгеров app.* оставляем DEBUG, чтобы видеть разбор таблицы повреждений
_APP_LEVEL = logging.DEBUG

_APP_FILE_HANDLER: logging.Handler | None = None


def _paths_same_file(a: str | None, b: str) -> bool:
    """Сравнение путей к лог-файлу (Windows: регистр и слэши)."""
    if not a:
        return False
    try:
        return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))
    except OSError:
        return False


class _FlushFileHandler(logging.FileHandler):
    """FileHandler с flush после каждой записи — строки сразу видны на диске (Windows)."""

    def emit(self, record: logging.LogRecord) -> None:
        super().emit(record)
        try:
            self.flush()
        except OSError:
            pass


def _ensure_app_file_handler() -> logging.Handler:
    global _APP_FILE_HANDLER
    if _APP_FILE_HANDLER is None:
        _APP_FILE_HANDLER = _FlushFileHandler(
            _LOG_FILE_RESOLVED,
            mode="a",
            encoding="utf-8",
        )
        _APP_FILE_HANDLER.setFormatter(logging.Formatter(_FORMAT))
    return _APP_FILE_HANDLER


def _root_has_console_stream(root: logging.Logger) -> bool:
    # FileHandler наследует StreamHandler — консоль считаем только «не файловые» обработчики
    return any(
        isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler)
        for h in root.handlers
    )


def _ensure_root_handlers() -> None:
    """
    Гарантирует запись в autoexpert.log на root, даже если root уже настроен (uvicorn и т.д.).
    Раньше при непустом root файловый handler не добавлялся — логи переставали попадать в файл.
    """
    root = logging.getLogger()
    if not any(
        _paths_same_file(getattr(h, "baseFilename", None), _LOG_FILE_RESOLVED)
        for h in root.handlers
    ):
        root.addHandler(_ensure_app_file_handler())
    if root.level == logging.NOTSET:
        root.setLevel(_ROOT_LEVEL)
    if not _root_has_console_stream(root):
        sh = logging.StreamHandler()
        sh.setFormatter(logging.Formatter(_FORMAT))
        root.addHandler(sh)


def get_logger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    _ensure_root_handlers()
    if name.startswith("app."):
        logger.setLevel(_APP_LEVEL)
    return logger
