"""Шифрование исходных значений PII (Fernet / PII_MAPPING_MASTER_KEY)."""

from __future__ import annotations

import hashlib
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings


class PrivacyCryptoError(RuntimeError):
    """Ключ не задан или повреждён."""


@lru_cache(maxsize=1)
def _fernet() -> Fernet:
    key = (settings.PII_MAPPING_MASTER_KEY or "").strip()
    if not key:
        raise PrivacyCryptoError(
            "PII_MAPPING_MASTER_KEY не задан — внешние AI-запросы с текстом заблокированы"
        )
    try:
        return Fernet(key.encode("ascii"))
    except Exception as e:
        raise PrivacyCryptoError(
            "PII_MAPPING_MASTER_KEY недействителен (нужен Fernet.generate_key())"
        ) from e


def encrypt_value(plaintext: str) -> str:
    return _fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_value(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except InvalidToken as e:
        raise PrivacyCryptoError("Не удалось расшифровать значение PII") from e


def value_hash(plaintext: str, *, entity_type: str) -> str:
    """Стабильный хеш для уникальности сущности в рамках дела (не логировать plaintext)."""
    norm = " ".join((plaintext or "").strip().lower().split())
    payload = f"{entity_type}|{norm}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def master_key_configured() -> bool:
    return bool((settings.PII_MAPPING_MASTER_KEY or "").strip())


def clear_crypto_cache() -> None:
    _fernet.cache_clear()
