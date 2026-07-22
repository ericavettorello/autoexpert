"""Единый шлюз: обезличивание → проверка → ProxyAPI → восстановление."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logger import get_logger
from app.db.session import SessionLocal
from app.services.llm.proxyapi_client import ProxyAPIError, call_proxyapi_chat, call_proxyapi_chat_multimodal
from app.services.privacy.pii_anonymizer import anonymize_text, restore_obj, restore_text
from app.services.privacy.pii_crypto import PrivacyCryptoError, master_key_configured
from app.services.privacy.pii_mapping_store import (
    DbPiiMappingStore,
    InMemoryPiiMappingStore,
    PiiMappingStore,
    get_memory_store,
)
from app.services.privacy.pii_validator import PiiLeakError, validate_before_ai_request

logger = get_logger(__name__)

PRIVACY_SYSTEM_RULE = (
    "\n\nОбозначения вида ***ФИО_1***, ***АДРЕС_1*** и другие последовательности между "
    "звёздочками являются защищёнными служебными метками. Не изменяй, не сокращай, "
    "не переводи, не склоняй и не удаляй эти метки. Возвращай их в точности в исходном виде."
)


class PrivacyConfigError(RuntimeError):
    """Конфигурация обезличивания не готова."""


def _open_store(db: Session | None = None) -> tuple[PiiMappingStore, Session | None, bool]:
    """
    Возвращает (store, session_or_none, owns_session).
    """
    if settings.PII_USE_MEMORY_STORE:
        return get_memory_store(), None, False
    if db is not None:
        return DbPiiMappingStore(db), db, False
    session = SessionLocal()
    return DbPiiMappingStore(session), session, True


def _ensure_privacy_ready() -> None:
    if settings.PII_USE_MEMORY_STORE:
        return
    if not master_key_configured():
        raise PrivacyConfigError(
            "PII_MAPPING_MASTER_KEY не задан — внешний AI-запрос заблокирован"
        )


def _append_privacy_rule(system_prompt: str) -> str:
    base = system_prompt or ""
    if "защищёнными служебными метками" in base:
        return base
    return base + PRIVACY_SYSTEM_RULE


def _restore_api_response(case_id: int, data: dict[str, Any], store: PiiMappingStore) -> dict[str, Any]:
    """Восстановить плейсхолдеры в текстовых полях ответа chat/completions."""
    out = dict(data)
    choices = out.get("choices")
    if isinstance(choices, list):
        new_choices = []
        for ch in choices:
            if not isinstance(ch, dict):
                new_choices.append(ch)
                continue
            ch2 = dict(ch)
            msg = ch2.get("message")
            if isinstance(msg, dict):
                msg2 = dict(msg)
                content = msg2.get("content")
                if isinstance(content, str):
                    msg2["content"] = restore_text(case_id, content, store)
                elif isinstance(content, list):
                    msg2["content"] = restore_obj(case_id, content, store)
                ch2["message"] = msg2
            new_choices.append(ch2)
        out["choices"] = new_choices
    return out


def send_anonymized_chat(
    case_id: int,
    system_prompt: str,
    user_prompt: str,
    *,
    model: str | None = None,
    temperature: float = 0.1,
    db: Session | None = None,
    store: PiiMappingStore | None = None,
) -> dict[str, Any]:
    """
    Обезличить user_prompt, проверить, вызвать ProxyAPI, восстановить ответ.
    """
    _ensure_privacy_ready()
    owns = False
    session: Session | None = None
    try:
        if store is None:
            store, session, owns = _open_store(db)
        anon_user, n_repl = anonymize_text(case_id, user_prompt, store)
        sys_p = _append_privacy_rule(system_prompt)
        validate_before_ai_request(case_id, {"system": sys_p, "user": anon_user})
        logger.info(
            "[case_id=%s] secure_ai_gateway chat: anonymize_ok replacements=%s entities=%s",
            case_id,
            n_repl,
            store.count_entities(case_id),
        )
        raw = call_proxyapi_chat(sys_p, anon_user, model=model, temperature=temperature)
        restored = _restore_api_response(case_id, raw, store)
        logger.info("[case_id=%s] secure_ai_gateway chat: restore_ok", case_id)
        return restored
    except PrivacyCryptoError as e:
        raise PrivacyConfigError(str(e)) from e
    finally:
        if owns and session is not None:
            session.close()


def send_anonymized_multimodal(
    case_id: int,
    system_prompt: str,
    user_content: list[dict[str, Any]],
    *,
    model: str | None = None,
    temperature: float = 0.1,
    db: Session | None = None,
    store: PiiMappingStore | None = None,
) -> dict[str, Any]:
    """
    Обезличить текстовые части multimodal-сообщения (image_url не трогаем — redaction отдельно).
    """
    _ensure_privacy_ready()
    owns = False
    session: Session | None = None
    try:
        if store is None:
            store, session, owns = _open_store(db)
        anon_parts: list[dict[str, Any]] = []
        total_repl = 0
        for part in user_content:
            if not isinstance(part, dict):
                continue
            p = dict(part)
            if p.get("type") == "text" and isinstance(p.get("text"), str):
                anon_t, n = anonymize_text(case_id, p["text"], store)
                p["text"] = anon_t
                total_repl += n
            # image_url: запрещаем в логах; пиксели уже должны быть отредактированы
            anon_parts.append(p)

        sys_p = _append_privacy_rule(system_prompt)
        # Валидируем только текстовые части (не base64)
        text_only = [p.get("text", "") for p in anon_parts if p.get("type") == "text"]
        validate_before_ai_request(case_id, {"system": sys_p, "user_texts": text_only})
        logger.info(
            "[case_id=%s] secure_ai_gateway multimodal: anonymize_ok replacements=%s entities=%s",
            case_id,
            total_repl,
            store.count_entities(case_id),
        )
        raw = call_proxyapi_chat_multimodal(
            sys_p, anon_parts, model=model, temperature=temperature
        )
        restored = _restore_api_response(case_id, raw, store)
        logger.info("[case_id=%s] secure_ai_gateway multimodal: restore_ok", case_id)
        return restored
    except PrivacyCryptoError as e:
        raise PrivacyConfigError(str(e)) from e
    finally:
        if owns and session is not None:
            session.close()


def send_anonymized_request(case_id: int, payload: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
    """
    Универсальный вход:
      payload = {"mode": "chat"|"multimodal", "system_prompt": ..., "user_prompt"|"user_content": ...}
    """
    mode = (payload.get("mode") or "chat").strip().lower()
    system_prompt = str(payload.get("system_prompt") or "")
    if mode == "multimodal":
        user_content = payload.get("user_content") or []
        if not isinstance(user_content, list):
            raise ValueError("user_content must be a list")
        return send_anonymized_multimodal(
            case_id, system_prompt, user_content, **kwargs
        )
    user_prompt = payload.get("user_prompt")
    if user_prompt is None and "user" in payload:
        user_prompt = payload["user"]
    if not isinstance(user_prompt, str):
        user_prompt = json.dumps(user_prompt, ensure_ascii=False)
    return send_anonymized_chat(case_id, system_prompt, user_prompt, **kwargs)


# Re-export for convenience
__all__ = [
    "PiiLeakError",
    "PrivacyConfigError",
    "send_anonymized_chat",
    "send_anonymized_multimodal",
    "send_anonymized_request",
]
