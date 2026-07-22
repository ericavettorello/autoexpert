"""
Клиент ProxyAPI (OpenAI-compatible): POST /v1/chat/completions.
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from app.core.config import settings
from app.core.logger import get_logger

logger = get_logger(__name__)


def _post_chat_completions_with_429_retry(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout: httpx.Timeout,
    *,
    log_prefix: str,
) -> httpx.Response:
    """
    POST chat/completions с повтором при HTTP 429 (Too Many Requests).
    401 и прочие коды не повторяем.
    """
    max_attempts = max(1, int(settings.PROXYAPI_RETRY_ON_429_MAX_ATTEMPTS))
    base_delay = max(0.0, float(settings.PROXYAPI_RETRY_ON_429_BASE_DELAY_SECONDS))

    for attempt in range(max_attempts):
        try:
            with httpx.Client(timeout=timeout) as client:
                response = client.post(url, headers=headers, json=payload)
        except httpx.TimeoutException:
            raise
        except httpx.RequestError:
            raise
        if response.status_code == 429 and attempt < max_attempts - 1:
            delay = base_delay * (2**attempt)
            logger.warning(
                "%s HTTP 429 — повтор через %.1f с (%s/%s)",
                log_prefix,
                delay,
                attempt + 1,
                max_attempts,
            )
            time.sleep(delay)
            continue
        return response


class ProxyAPIError(Exception):
    """Ошибка вызова ProxyAPI (сеть, HTTP, пустой ответ)."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        body_preview: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.body_preview = body_preview


def call_proxyapi_chat(
    system_prompt: str,
    user_prompt: str,
    model: str | None = None,
    temperature: float = 0.1,
) -> dict[str, Any]:
    """
    Вызов chat/completions. Возвращает полный JSON-ответ API (dict).

    Raises:
        ProxyAPIError: нет ключа, сеть, не-2xx, невалидный JSON ответа.
    """
    api_key = (settings.PROXYAPI_API_KEY or "").strip()
    if not api_key:
        raise ProxyAPIError("PROXYAPI_API_KEY не задан в настройках")

    base = (settings.PROXYAPI_BASE_URL or "").rstrip("/")
    if not base:
        raise ProxyAPIError("PROXYAPI_BASE_URL пуст")

    url = f"{base}/chat/completions"
    use_model = (model or settings.PROXYAPI_MODEL or "").strip()
    if not use_model:
        raise ProxyAPIError("Модель не задана (PROXYAPI_MODEL)")

    timeout = httpx.Timeout(settings.PROXYAPI_TIMEOUT_SECONDS)

    payload: dict[str, Any] = {
        "model": use_model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
    }

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    try:
        response = _post_chat_completions_with_429_retry(
            url,
            headers,
            payload,
            timeout,
            log_prefix="ProxyAPI",
        )
    except httpx.TimeoutException as e:
        logger.error("ProxyAPI timeout: %s", e)
        raise ProxyAPIError(f"ProxyAPI timeout: {e}") from e
    except httpx.RequestError as e:
        logger.error("ProxyAPI request error: %s", e)
        raise ProxyAPIError(f"ProxyAPI request failed: {e}") from e

    body_preview = None
    if response.text:
        # Не логируем тело ответа (может содержать текст модели / PII) — только длина
        body_preview = f"(body_len={len(response.text)})"

    if response.status_code >= 400:
        logger.error(
            "ProxyAPI HTTP %s: %s",
            response.status_code,
            body_preview or "(пустое тело)",
        )
        raise ProxyAPIError(
            f"ProxyAPI HTTP {response.status_code}",
            status_code=response.status_code,
            body_preview=None,
        )

    try:
        data = response.json()
    except ValueError as e:
        logger.error("ProxyAPI: ответ не JSON: %s", body_preview)
        raise ProxyAPIError("ProxyAPI: ответ не является JSON") from e

    if not isinstance(data, dict):
        raise ProxyAPIError("ProxyAPI: корень ответа не объект JSON")

    return data


def call_proxyapi_chat_multimodal(
    system_prompt: str,
    user_content: list[dict[str, Any]],
    model: str | None = None,
    temperature: float = 0.1,
) -> dict[str, Any]:
    """
    Вызов chat/completions с мультимодальным user-сообщением (OpenAI-формат).

    user_content: список частей, например:
      [{"type": "text", "text": "..."}, {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,..."}}]
    """
    api_key = (settings.PROXYAPI_API_KEY or "").strip()
    if not api_key:
        raise ProxyAPIError("PROXYAPI_API_KEY не задан в настройках")

    base = (settings.PROXYAPI_BASE_URL or "").rstrip("/")
    if not base:
        raise ProxyAPIError("PROXYAPI_BASE_URL пуст")

    url = f"{base}/chat/completions"
    use_model = (model or settings.PROXYAPI_MODEL or "").strip()
    if not use_model:
        raise ProxyAPIError("Модель не задана (PROXYAPI_MODEL)")

    timeout = httpx.Timeout(settings.PROXYAPI_TIMEOUT_SECONDS)

    payload: dict[str, Any] = {
        "model": use_model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        "temperature": temperature,
    }

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    try:
        response = _post_chat_completions_with_429_retry(
            url,
            headers,
            payload,
            timeout,
            log_prefix="ProxyAPI multimodal",
        )
    except httpx.TimeoutException as e:
        logger.error("ProxyAPI multimodal timeout: %s", e)
        raise ProxyAPIError(f"ProxyAPI timeout: {e}") from e
    except httpx.RequestError as e:
        logger.error("ProxyAPI multimodal request error: %s", e)
        raise ProxyAPIError(f"ProxyAPI request failed: {e}") from e

    body_len = len(response.text) if response.text else 0
    body_meta = f"(body_len={body_len})" if body_len else None

    if response.status_code >= 400:
        logger.error(
            "ProxyAPI multimodal HTTP %s: %s",
            response.status_code,
            body_meta or "(пустое тело)",
        )
        raise ProxyAPIError(
            f"ProxyAPI HTTP {response.status_code}",
            status_code=response.status_code,
            body_preview=None,
        )

    try:
        data = response.json()
    except ValueError as e:
        logger.error("ProxyAPI multimodal: ответ не JSON: %s", body_meta)
        raise ProxyAPIError("ProxyAPI: ответ не является JSON") from e

    if not isinstance(data, dict):
        raise ProxyAPIError("ProxyAPI: корень ответа не объект JSON")

    return data
