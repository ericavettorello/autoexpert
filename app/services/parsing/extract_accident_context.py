"""
Извлечение структурированного контекста ДТП из circumstance_sources (документы об обстоятельствах).

Используется для Question 2. Только извлечение структуры из текстов — не финальный ответ на вопрос.
"""

from __future__ import annotations

import json
from typing import Any

from app.core.config import settings
from app.core.logger import get_logger
from app.services.llm.gpt_json_utils import extract_json_object_from_response
from app.services.llm.proxyapi_client import ProxyAPIError
from app.services.privacy.secure_ai_gateway import (
    PiiLeakError,
    PrivacyConfigError,
    send_anonymized_chat,
)

logger = get_logger(__name__)

SYSTEM_PROMPT_ACCIDENT_CONTEXT = """Ты — помощник по разбору материалов ДТП (заявления, документы органов, схемы в текстовом виде).

Задача: по переданным фрагментам текстов из документов об обстоятельствах ДТП извлечь СТРУКТУРУ (не давать юридических выводов, не обсуждать вину).

Верни СТРОГО один JSON без markdown и без текста вне JSON.

Схема:
{
  "collision_type": "строка — характер события/столкновения или пустая строка",
  "impact_zone": "строка — зона первичного контакта / направление удара (если указано) или пустая строка",
  "mentioned_sides": ["левая", "передняя"],
  "movement_context": "строка — перестроение, разворот, остановка и т.п. или пустая строка",
  "possibly_affected_parts": ["строка — какие элементы ТС могли пострадать по описанию, или пустой массив"],
  "source_summary": "строка — краткая связная выжимка обстоятельств из текстов"
}

Правила:
- опирайся только на переданные тексты; не выдумывай факты
- если данных нет — пустые строки и пустые массивы
- mentioned_sides — стороны/части ТС, явно упомянутые в контексте удара (левая, правая, передняя, задняя и т.д.)
"""


def _circumstance_document_ids(circumstance_sources: list[Any]) -> list[int]:
    ids: list[int] = []
    for item in circumstance_sources or []:
        if isinstance(item, dict):
            did = item.get("document_id")
            if did is not None:
                ids.append(int(did))
        elif isinstance(item, int):
            ids.append(item)
    # сохраняем порядок, убираем дубли
    seen: set[int] = set()
    out: list[int] = []
    for i in ids:
        if i not in seen:
            seen.add(i)
            out.append(i)
    return out


def _bundle_circumstance_texts(
    text_results: list[dict[str, Any]],
    doc_ids: list[int],
    max_per_doc: int,
    max_total: int,
) -> tuple[str, list[int]]:
    by_id = {r.get("document_id"): r for r in text_results or [] if r.get("document_id") is not None}
    parts: list[str] = []
    total = 0
    used_ids: list[int] = []
    for did in doc_ids:
        r = by_id.get(did) or {}
        text = (r.get("text") or "").strip()
        if not text:
            continue
        chunk = text[:max_per_doc]
        if total + len(chunk) > max_total:
            break
        fn = r.get("filename") or str(did)
        parts.append(f"--- document_id={did} filename={fn} ---\n{chunk}")
        total += len(chunk)
        used_ids.append(did)
    return "\n\n".join(parts), used_ids


def _normalize_accident_payload(
    parsed: dict[str, Any] | None,
    source_documents: list[int],
) -> dict[str, Any]:
    if not parsed:
        parsed = {}
    sides = parsed.get("mentioned_sides")
    if not isinstance(sides, list):
        sides = []
    sides = [str(x).strip() for x in sides if isinstance(x, str) and x.strip()]

    parts_aff = parsed.get("possibly_affected_parts")
    if not isinstance(parts_aff, list):
        parts_aff = []
    parts_aff = [str(x).strip() for x in parts_aff if isinstance(x, str) and x.strip()]

    return {
        "collision_type": str(parsed.get("collision_type") or "").strip(),
        "impact_zone": str(parsed.get("impact_zone") or "").strip(),
        "mentioned_sides": sides,
        "movement_context": str(parsed.get("movement_context") or "").strip(),
        "possibly_affected_parts": parts_aff,
        "source_summary": str(parsed.get("source_summary") or "").strip(),
        "source_documents": list(source_documents),
    }


def _finalize_accident_context(
    source_documents: list[int],
    *,
    parsed: dict[str, Any] | None = None,
    error: str | None = None,
    extraction_method: str | None = None,
    raw_preview: str | None = None,
    used_source_documents: list[int] | None = None,
    partial_text_coverage: bool = False,
) -> dict[str, Any]:
    """
    Единый формат для downstream (Question 2): всегда поля контекста + error ("" при успехе).
    """
    out = _normalize_accident_payload(parsed, source_documents)
    out["error"] = "" if error is None else str(error)
    if extraction_method is not None:
        out["extraction_method"] = extraction_method
    if raw_preview is not None:
        out["raw_preview"] = raw_preview
    if used_source_documents is not None:
        out["used_source_documents"] = list(used_source_documents)
    if partial_text_coverage:
        out["partial_text_coverage"] = True
    return out


def accident_context_failure(
    error: str,
    circumstance_sources: list[Any] | None = None,
) -> dict[str, Any]:
    """Единый формат при необработанном исключении вне extract_accident_context (например, в шаге pipeline)."""
    ids = _circumstance_document_ids(circumstance_sources or [])
    return _finalize_accident_context(
        ids,
        error=error,
        extraction_method="exception",
    )


def extract_accident_context(
    case_id: int,
    circumstance_sources: list[dict[str, Any]],
    text_results: list[dict[str, Any]],
) -> dict[str, Any]:
    """
    Собирает accident context из текстов документов circumstance_sources.

    Всегда один и тот же набор полей контекста + ключ error ("" при успехе, непустая строка при сбое).
    """
    doc_ids = _circumstance_document_ids(circumstance_sources)

    if not doc_ids:
        logger.info("[case_id=%s] Accident context: нет circumstance_sources", case_id)
        return _finalize_accident_context(
            [],
            error=None,
            extraction_method="no_sources",
        )

    max_per = max(500, int(settings.PROXYAPI_MAX_TEXT_CHARS_PER_DOC))
    max_total = max(0, int(settings.PROXYAPI_MAX_TOTAL_TEXT_CHARS))
    bundle, used_ids = _bundle_circumstance_texts(text_results, doc_ids, max_per, max_total)

    if not bundle.strip():
        logger.warning("[case_id=%s] Accident context: нет извлечённого текста по circumstance_sources", case_id)
        return _finalize_accident_context(
            doc_ids,
            error=None,
            extraction_method="no_text",
            used_source_documents=used_ids or doc_ids,
        )

    if not (settings.PROXYAPI_API_KEY or "").strip():
        logger.warning("[case_id=%s] Accident context: пропуск GPT — нет PROXYAPI_API_KEY", case_id)
        return _finalize_accident_context(
            doc_ids,
            error=None,
            extraction_method="skipped_no_api_key",
            used_source_documents=used_ids or doc_ids,
        )

    user_prompt = json.dumps(
        {
            "case_id": case_id,
            "instruction": "Извлеки структуру по схеме из system prompt только из поля texts_bundle.",
            "texts_bundle": bundle,
        },
        ensure_ascii=False,
        indent=2,
    )

    logger.info(
        "[case_id=%s] Accident context: документов в bundle=%s, размер texts bundle=%s симв., "
        "размер user_prompt=%s симв.",
        case_id,
        len(used_ids),
        len(bundle),
        len(user_prompt),
    )

    try:
        api = send_anonymized_chat(
            case_id,
            SYSTEM_PROMPT_ACCIDENT_CONTEXT,
            user_prompt,
            model=settings.PROXYAPI_MODEL,
            temperature=float(settings.PROXYAPI_TEMPERATURE_PRIMARY),
        )
    except (ProxyAPIError, PiiLeakError, PrivacyConfigError) as e:
        logger.error("[case_id=%s] Accident context GPT error: %s", case_id, e)
        return _finalize_accident_context(
            doc_ids,
            error=str(e),
            extraction_method="proxyapi_error",
            used_source_documents=used_ids or doc_ids,
        )

    choices = api.get("choices") or []
    content = ""
    if choices:
        msg = (choices[0] or {}).get("message") or {}
        c = msg.get("content")
        if isinstance(c, list):
            content = "".join(
                (p.get("text") or "") if isinstance(p, dict) else str(p) for p in c
            )
        else:
            content = c if isinstance(c, str) else str(c or "")

    parsed = extract_json_object_from_response(content)
    if not parsed:
        logger.error("[case_id=%s] Accident context: невалидный JSON от GPT", case_id)
        return _finalize_accident_context(
            doc_ids,
            error="Invalid JSON from GPT",
            extraction_method="invalid_json",
            raw_preview=content[:400].replace("\n", " "),
            used_source_documents=used_ids or doc_ids,
        )

    partial = set(used_ids or []) != set(doc_ids)
    out = _finalize_accident_context(
        doc_ids,
        parsed=parsed,
        error=None,
        extraction_method="gpt",
        used_source_documents=used_ids or doc_ids,
        partial_text_coverage=partial,
    )
    logger.info("[case_id=%s] Accident context извлечён (gpt)", case_id)
    return out
