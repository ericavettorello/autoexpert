import os
from contextlib import asynccontextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi import FastAPI, Depends
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.v1.router import router as v1_router
from app.core.logger import LOG_FILE, get_logger

logger = get_logger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_ALEMBIC_INI = _PROJECT_ROOT / "alembic.ini"


def _run_alembic_upgrade_head() -> None:
    """
    Применить миграции до head при старте API.
    Иначе после добавления колонок в модели SQLAlchemy запросы к cases падают
    (например, нет result_questions_docx_path), а фронт показывает «Не удалось загрузить архив дел».
    """
    if not _ALEMBIC_INI.is_file():
        logger.warning("alembic.ini не найден (%s), миграции пропущены", _ALEMBIC_INI)
        return
    prev = os.getcwd()
    try:
        os.chdir(_PROJECT_ROOT)
        cfg = Config(str(_ALEMBIC_INI))
        command.upgrade(cfg, "head")
        logger.info("БД: миграции Alembic применены (upgrade head)")
    except Exception:
        logger.exception("БД: не удалось выполнить alembic upgrade head")
        raise
    finally:
        os.chdir(prev)


@asynccontextmanager
async def lifespan(app: FastAPI):
    skip = os.getenv("DISABLE_ALEMBIC_STARTUP", "").strip().lower() in ("1", "true", "yes")
    if skip:
        logger.warning("Alembic при старте отключён (DISABLE_ALEMBIC_STARTUP)")
    else:
        _run_alembic_upgrade_head()
    logger.info("Backend started. Файл логов: %s", LOG_FILE)
    yield


app = FastAPI(
    title="AutoExpert NTE System",
    description="Система автоматизации обработки материалов НТЭ",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS: чтобы frontend на localhost:5173 (и с других портов) мог ходить в API
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost", "http://127.0.0.1"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(v1_router, prefix="/api/v1")

# Сохраняем стандартную генерацию OpenAPI, чтобы вызывать её и только потом патчить
_original_openapi = app.openapi


def _patch_openapi_file_schemas(schema: dict) -> None:
    """Патчит схемы полей файлов: array of string → array(binary) для Swagger (OAS 3.0)."""
    def patch_props(props: dict) -> None:
        for prop in (props or {}).values():
            if not isinstance(prop, dict) or prop.get("type") != "array":
                continue
            items = prop.get("items")
            if isinstance(items, dict) and items.get("type") == "string":
                prop["items"] = {"type": "string", "format": "binary"}
                if "contentMediaType" in prop["items"]:
                    del prop["items"]["contentMediaType"]

    # 1) Inline schema в requestBody
    paths = schema.get("paths") or {}
    if isinstance(paths, dict):
        for methods in paths.values():
            if not isinstance(methods, dict):
                continue
            for method in ("post", "put", "patch"):
                form = (methods.get(method) or {}).get("requestBody", {}).get("content", {}).get("multipart/form-data") or {}
                sch = form.get("schema") or {}
                if "$ref" not in sch:
                    patch_props(sch.get("properties"))

    # 2) Схемы в components/schemas (используются через $ref для multipart)
    comp = schema.get("components") or {}
    schemas = comp.get("schemas") or {}
    if isinstance(schemas, dict):
        for s in schemas.values():
            if isinstance(s, dict):
                patch_props(s.get("properties"))


def _custom_openapi():
    if app.openapi_schema:
        return app.openapi_schema
    # Используем стандартную генерацию FastAPI, затем патчим схемы файлов
    app.openapi_schema = _original_openapi()
    try:
        _patch_openapi_file_schemas(app.openapi_schema)
    except Exception:
        pass
    return app.openapi_schema


app.openapi = _custom_openapi


@app.get("/")
def root():
    return {"message": "AutoExpert API is running"}


@app.get("/health")
def health_check():
    return {"status": "ok"}


@app.get("/db/ping")
def db_ping(db: Session = Depends(get_db)):
    result = db.execute(text("SELECT 1")).scalar()
    return {"db": "ok", "select": result}
