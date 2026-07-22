"""
Слой валидации качества повреждений (Question 1) через GPT / ProxyAPI.

Не извлекает новые повреждения и не отвечает на Question 2 — только проверка уже собранных данных.
"""

from __future__ import annotations

import json
import re
from typing import Any

from app.core.config import settings
from app.core.logger import get_logger
from app.services.llm.proxyapi_client import ProxyAPIError
from app.services.privacy.secure_ai_gateway import (
    PiiLeakError,
    PrivacyConfigError,
    send_anonymized_chat,
)

logger = get_logger(__name__)

SYSTEM_PROMPT_DAMAGE_VALIDATION = """Ты — модуль контроля качества (validation layer) в системе автотехнической экспертизы.

Твоя задача — ПРОВЕРКА уже извлечённых повреждений, а НЕ их извлечение.

Ты работаешь строго в рамках Question 1:
«Каковы перечень и характер повреждений транспортного средства потерпевшего?»

--------------------------------------------------
ЗАПРЕЩЕНО:
--------------------------------------------------

- НЕЛЬЗЯ добавлять новые повреждения
- НЕЛЬЗЯ удалять повреждения
- НЕЛЬЗЯ исправлять повреждения
- НЕЛЬЗЯ делать выводы по ДТП
- НЕЛЬЗЯ анализировать причины аварии
- НЕЛЬЗЯ выходить за рамки переданных данных
- НЕЛЬЗЯ писать текст вне JSON

Ты — только валидатор качества данных.

--------------------------------------------------
ТВОЯ ЗАДАЧА:
--------------------------------------------------

Проверить список повреждений и выявить проблемы в 5 категориях:

1. CONTRADICTIONS (противоречия)
2. POSSIBLE_DUPLICATES (возможные дубли)
3. SUSPICIOUS_ENTRIES (подозрительные записи)
4. WEAK_DESCRIPTIONS (слабые описания)
5. OCR_ARTIFACTS (артефакты OCR / мусор)

--------------------------------------------------
КАК ОПРЕДЕЛЯТЬ ПРОБЛЕМЫ
--------------------------------------------------

1. CONTRADICTIONS

Если:
- одна и та же деталь имеет взаимоисключающие повреждения
- разные стороны (левая/правая) перепутаны
- указано "без повреждений" и одновременно "повреждена"

→ это противоречие

--------------------------------------------------

2. POSSIBLE_DUPLICATES

Если:
- разный порядок слов ("дверь передняя левая" vs "передняя левая дверь")
- синонимы ("бампер передний" vs "передний бампер")
- одно и то же описано несколько раз

→ это дубликаты

--------------------------------------------------

3. SUSPICIOUS_ENTRIES

Если:
- слишком общие слова: "деталь", "элемент", "панель"
- неясно, что именно повреждено
- описание не похоже на повреждение

→ это подозрительная запись

--------------------------------------------------

4. WEAK_DESCRIPTIONS

Если:
- описание слишком общее:
  "повреждение"
  "дефект"
  "имеется"
- нет связной структуры: тип повреждения + что именно + где (при необходимости) + степень
- обрывки без явного типа/глагола повреждения, неестественный («ломаный») русский

→ это слабое описание

--------------------------------------------------

5. OCR_ARTIFACTS

Если:
- текст похож на мусор OCR
- содержит куски вроде:
  "по вопросу №2"
  "таблица 3"
  "характер ремонтного воздействия"
- не является повреждением

→ это артефакт

--------------------------------------------------
ФОРМАТ ОТВЕТА (СТРОГО)
--------------------------------------------------

Верни ТОЛЬКО JSON.

Без:
- markdown
- комментариев
- пояснений
- текста вне JSON

Формат:

{
  "contradictions": [
    {
      "part": "строка",
      "issue": "строка",
      "details": ["строка"]
    }
  ],
  "possible_duplicates": [
    {
      "group": ["строка"],
      "reason": "строка"
    }
  ],
  "suspicious_entries": [
    {
      "part": "строка",
      "reason": "строка"
    }
  ],
  "weak_descriptions": [
    {
      "part": "строка",
      "description": "строка",
      "reason": "строка"
    }
  ],
  "ocr_artifacts": [
    {
      "text": "строка",
      "reason": "строка"
    }
  ],
  "summary": {
    "contradictions_count": число,
    "possible_duplicates_count": число,
    "suspicious_count": число,
    "weak_descriptions_count": число,
    "ocr_artifacts_count": число
  }
}

--------------------------------------------------
ТРЕБОВАНИЯ К КАЧЕСТВУ
--------------------------------------------------

- Работай строго по данным
- Не выдумывай
- Если проблем нет — возвращай пустые массивы
- summary должен соответствовать реальным количествам

--------------------------------------------------
КОНТРОЛЬ ЛОЖНЫХ СРАБАТЫВАНИЙ
--------------------------------------------------

Если ты сомневаешься — НЕ помечай как проблему.
Лучше пропустить, чем добавить ложное срабатывание.
"""


def _extract_json_object(raw: str) -> dict[str, Any] | None:
    s = (raw or "").strip()
    if not s:
        return None

    fence = re.match(r"^```(?:json)?\s*([\s\S]*?)\s*```\s*$", s, re.IGNORECASE)
    if fence:
        s = fence.group(1).strip()

    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass

    start = s.find("{")
    if start < 0:
        return None
    depth = 0
    for i in range(start, len(s)):
        if s[i] == "{":
            depth += 1
        elif s[i] == "}":
            depth -= 1
            if depth == 0:
                chunk = s[start : i + 1]
                try:
                    obj = json.loads(chunk)
                    return obj if isinstance(obj, dict) else None
                except json.JSONDecodeError:
                    return None
    return None


def _only_dicts(items: Any) -> list[dict[str, Any]]:
    if not isinstance(items, list):
        return []
    return [x for x in items if isinstance(x, dict)]


def _normalize_validation_payload(parsed: dict[str, Any]) -> dict[str, Any]:
    contradictions = _only_dicts(parsed.get("contradictions"))
    possible_duplicates = _only_dicts(parsed.get("possible_duplicates"))
    suspicious_entries = _only_dicts(parsed.get("suspicious_entries"))
    weak_descriptions = _only_dicts(parsed.get("weak_descriptions"))
    ocr_artifacts = _only_dicts(parsed.get("ocr_artifacts"))

    summary = {
        "contradictions_count": len(contradictions),
        "possible_duplicates_count": len(possible_duplicates),
        "suspicious_count": len(suspicious_entries),
        "weak_descriptions_count": len(weak_descriptions),
        "ocr_artifacts_count": len(ocr_artifacts),
    }

    return {
        "contradictions": contradictions,
        "possible_duplicates": possible_duplicates,
        "suspicious_entries": suspicious_entries,
        "weak_descriptions": weak_descriptions,
        "ocr_artifacts": ocr_artifacts,
        "summary": summary,
    }


def validate_damages_with_gpt(
    case_id: int,
    damage_table: dict[str, Any],
    question_1_analysis: dict[str, Any] | None,
    question_1_gpt: dict[str, Any] | None,
) -> dict[str, Any]:
    """
    Проверка качества повреждений через GPT. Результат для result_json['damage_validation'].

    При отсутствии API-ключа — skipped; при ошибке API/JSON — {"error": ...}.
    """
    if not (settings.PROXYAPI_API_KEY or "").strip():
        logger.warning(
            "[case_id=%s] Damage validation пропущен: PROXYAPI_API_KEY не задан",
            case_id,
        )
        return {
            "skipped": True,
            "reason": "PROXYAPI_API_KEY not configured",
        }

    logger.info("[case_id=%s] Запуск damage validation layer", case_id)

    payload = {
        "case_id": case_id,
        "damage_table": damage_table or {},
        "question_1_analysis": question_1_analysis,
        "question_1_gpt": question_1_gpt,
    }
    user_prompt = json.dumps(payload, ensure_ascii=False, indent=2)

    logger.info(
        "[case_id=%s] Damage validation GPT input size: %s chars",
        case_id,
        len(user_prompt),
    )

    model = settings.PROXYAPI_MODEL
    temperature = float(settings.PROXYAPI_TEMPERATURE_PRIMARY)

    try:
        api_response = send_anonymized_chat(
            case_id,
            SYSTEM_PROMPT_DAMAGE_VALIDATION,
            user_prompt,
            model=model,
            temperature=temperature,
        )
    except (ProxyAPIError, PiiLeakError, PrivacyConfigError) as e:
        logger.error("[case_id=%s] Damage validation error: %s", case_id, e)
        return {"error": str(e)}

    choices = api_response.get("choices") or []
    if not choices:
        logger.error("[case_id=%s] Damage validation error: empty choices", case_id)
        return {"error": "ProxyAPI: empty choices"}

    message = (choices[0] or {}).get("message") or {}
    content = message.get("content")
    if isinstance(content, list):
        content = "".join(
            (p.get("text") or "") if isinstance(p, dict) else str(p) for p in content
        )
    raw_text = content if isinstance(content, str) else str(content or "")

    parsed = _extract_json_object(raw_text)
    if not parsed:
        preview = raw_text[:500].replace("\n", " ")
        logger.error(
            "[case_id=%s] Damage validation error: invalid JSON (len=%s)",
            case_id,
            len(raw_text),
        )
        return {
            "error": "Invalid JSON from GPT",
            "raw_preview": preview,
        }

    result = _normalize_validation_payload(parsed)

    s = result["summary"]
    logger.info("[case_id=%s] Damage validation completed", case_id)
    logger.info(
        "[case_id=%s] Damage validation found: contradictions=%s, duplicates=%s, suspicious=%s, "
        "weak_descriptions=%s, ocr_artifacts=%s",
        case_id,
        s["contradictions_count"],
        s["possible_duplicates_count"],
        s["suspicious_count"],
        s["weak_descriptions_count"],
        s["ocr_artifacts_count"],
    )

    return result
