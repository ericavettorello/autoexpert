import os

from dotenv import load_dotenv
from pydantic_settings import BaseSettings

load_dotenv()

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")


class Settings(BaseSettings):
    DATABASE_URL: str
    STORAGE_DIR: str = "storage"
    REDIS_URL: str = "redis://localhost:6379/0"

    # JWT
    SECRET_KEY: str = "change-me-in-production-use-env"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24  # 1 день

    # Опционально: пути к Tesseract и Poppler, если не в PATH (например на Windows)
    TESSERACT_CMD: str | None = None  # например: C:/Program Files/Tesseract-OCR/tesseract.exe
    POPPLER_PATH: str | None = None   # например: C:/Program Files/poppler-0.68.0/bin

    # ProxyAPI (OpenAI-compatible), Question 1 GPT — без ключа шаг анализа пропускается
    PROXYAPI_BASE_URL: str = "https://openai.api.proxyapi.ru/v1"
    PROXYAPI_API_KEY: str | None = None
    PROXYAPI_MODEL: str = "openai/gpt-5.4-mini"
    PROXYAPI_TIMEOUT_SECONDS: float = 120.0
    PROXYAPI_MAX_TEXT_CHARS_PER_DOC: int = 12000
    # Суммарный лимит символов текста в bundle (circumstance_sources → extract_accident_context; также question1)
    PROXYAPI_MAX_TOTAL_TEXT_CHARS: int = 50000
    # Жёсткий лимит user prompt Question 2 (damage matching): json.dumps(payload); при ужатии — отдельный log
    PROXYAPI_MAX_Q2_PROMPT_CHARS: int = 50000
    # Основная температура GPT (extract_accident_context, Question 1/2 и др.); fallback см. ниже
    PROXYAPI_TEMPERATURE_PRIMARY: float = 0.1
    PROXYAPI_TEMPERATURE_FALLBACK: float = 0.3
    PROXYAPI_TEMPERATURE_FALLBACK_ENABLED: bool = True
    # Повтор запроса при HTTP 429 (лимит запросов провайдера)
    PROXYAPI_RETRY_ON_429_MAX_ATTEMPTS: int = 4
    PROXYAPI_RETRY_ON_429_BASE_DELAY_SECONDS: float = 2.0
    # Vision (chat + image_url base64); None = та же модель, что PROXYAPI_MODEL
    PROXYAPI_VISION_MODEL: str | None = None
    VISION_MAX_PHOTOS_PER_REQUEST: int = 4  # 3–5, по умолчанию 4
    VISION_MAX_IMAGE_DIMENSION: int = 2048
    VISION_JPEG_QUALITY: int = 85
    # Пауза между последовательными вызовами Vision (одно фото = один запрос), снижает 429
    VISION_DELAY_BETWEEN_REQUESTS_SECONDS: float = 1.5

    # Fernet-ключ для шифрования таблицы соответствий PII (обязателен для внешних AI-вызовов)
    # python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    PII_MAPPING_MASTER_KEY: str | None = None
    # Использовать in-memory store вместо БД (только тесты / отладка)
    PII_USE_MEMORY_STORE: bool = False

    model_config = {
        "env_file": ".env",
        "env_file_encoding": "utf-8",
        "extra": "ignore",
    }


settings = Settings()
