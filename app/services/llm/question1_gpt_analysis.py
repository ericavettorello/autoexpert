"""
GPT-анализ Question 1 поверх rule-based данных (ProxyAPI).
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
from app.services.parsing.analyze_damage_sources import (
    _canonical_part_key,
    collapse_gpt_normalized_damages,
)

logger = get_logger(__name__)

# Строки из rule-based question_1_analysis, не попавшие в ответ модели (сопоставление по ключу деталь+описание).
REASON_NOT_IN_GPT_NORMALIZED = "Не вошло в normalized_damages модели GPT"

SYSTEM_PROMPT_Q1 = """Ты — помощник по анализу автотехнических материалов (экспертные заключения, акты, фотоматериалы).

ГЛАВНОЕ ПРАВИЛО — ШАБЛОН ОПИСАНИЯ
Все формулировки характера повреждений строятся ТОЛЬКО по схеме (для поля description; название детали — в part, не повторяй его дословно в начале каждого пункта):
[ТИП ПОВРЕЖДЕНИЯ] + [ЧТО ИМЕННО ПОВРЕЖДЕНО] + [ГДЕ / локализация при необходимости] + (СТЕПЕНЬ: лёгкое|среднее|сильное)

Правильные примеры целиком (как эталон связности; в JSON разнеси: part ↔ description):
- бампер передний: деформация передней облицовки и креплений (сильное)
- капот: деформация передней части с нарушением геометрии (сильное)
- фара правая: разрушение корпуса и креплений (сильное)

В поле description каждого пункта (через «;») — только часть после названия детали: тип + конкретика + где + (степень).

КРИТИЧЕСКОЕ ОБЪЕДИНЕНИЕ ДЕТАЛЕЙ — БЛОК ФАРЫ
Следующие подписи — ОДНА деталь (одна строка в normalized_damages), не делить на строки таблицы:
фара; корпус фары; панель рядом с фарой / в зоне крепления фары; кромка фары / корпуса фары; пластиковый элемент рядом с фарой.
Нормализуй название к одной форме: «правая фара» / «левая фара» / «передняя фара» / «задняя фара» (по стороне и оси из материалов); если сторона одна — одна деталь, все повреждения в одном description.

АЛГОРИТМ ПЕРЕД ТАБЛИЦЕЙ (выполни мысленно, затем JSON):
1) Найти все детали по всем документам и фото.
2) Объединить поддетали в одну основную (в т.ч. блок фары — см. выше; бампер общий и бампер с уточнением стороны — одна деталь, если это один элемент).
3) Перенести ВСЕ повреждения в одну запись на деталь (в description через «;»).
4) Только после этого формировать normalized_damages и final_answer.

АНТИ-ДУБЛИ И «УСТАЛОСТЬ» МОДЕЛИ
- Если подряд в исходных данных встречаются одинаковые детали — ОБЪЕДИНИ в одну запись.
- Если одна деталь описана более одного раза разными фразами — ОБЪЕДИНИ; не плодить строки.

ЯЗЫК ПЕРЕД ВЫВОДОМ
Проверь формулировки: нет ли обрывков без глагола/типа повреждения; нет ли «ломаного» русского. Если да — перепиши нормальными полными фразами по шаблону выше.

ГЛАВНАЯ ЛОГИКА (порядок обязателен):
1) Учти ВСЕ документы и ВСЕ фотоматериалы (не останавливайся на первых снимках).
2) Сгруппируй по деталям (не веди отдельные списки «из отчёта» и «из фото»).
3) Одна деталь = одна запись в normalized_damages; все повреждения детали — в одном description.

Запрещено: одна строка таблицы = одна фотография; дублировать одну деталь; описывать каждый снимок отдельно вместо группировки по детали.

Твоя задача — ответить ТОЛЬКО на Вопрос 1:
«Каковы перечень и характер повреждений транспортного средства потерпевшего?»

СТРУКТУРА description (несколько повреждений — через «;»):
Каждый пункт: тип повреждения (существительное или конструкция с глаголом/отглагольным: деформация, разрыв, разрушение, царапины…) + что именно + где при необходимости + (лёгкое|среднее|сильное).

Классификация степени:
- Лёгкое: поверхностные царапины; потёртости; незначительные дефекты ЛКП; без деформации.
- Среднее: вмятины; частичная деформация; трещины; локальные нарушения формы.
- Сильное: разрывы; разрушение; отсутствие элементов; сильная деформация; нарушение геометрии.

Запрещено:
- «повреждение», «имеется повреждение», «указано в перечне» без конкретики;
- повторять подряд одно и то же;
- номинальные списки без типа и степени.

Обязательно:
- чёткий русский язык, полные фразы;
- все фото по детали учтены в содержании выводов (имена файлов в JSON не перечисляй).

Дополнительно:
- Не анализируй вопрос 2; не обсуждай ДТП и вину.
- «угол бампера», мелкие крепления — в составе основной детали (бампер, фара и т.д.).
- Опирайся только на данные из сообщения. Не выдумывай повреждений.
- Верни СТРОГО один JSON-объект без markdown и ```.

Схема JSON (ключи обязательны):
{
  "normalized_damages": [
    {
      "part": "одна деталь — одна строка (нормализованное имя)",
      "damage_type": "краткое резюме по детали одной фразой",
      "description": "все повреждения по шаблону [тип]+[что]+[где]+(степень), пункты через «;»"
    }
  ],
  "final_answer": "краткий связный ответ на Вопрос 1 в стиле экспертизы",
  "summary": {
    "total_damages": <число элементов normalized_damages>
  }
}
"""


def _truncate(text: str, max_chars: int) -> str:
    text = text or ""
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + "\n\n[…текст обрезан по лимиту PROXYAPI_MAX_TEXT_CHARS_PER_DOC…]"


def _extract_json_object(raw: str) -> dict[str, Any] | None:
    """Достаёт первый JSON-объект из ответа модели (снимает возможные ``` fences)."""
    s = (raw or "").strip()
    if not s:
        return None

    # Снять markdown-обёртку ```json ... ```
    fence = re.match(r"^```(?:json)?\s*([\s\S]*?)\s*```\s*$", s, re.IGNORECASE)
    if fence:
        s = fence.group(1).strip()

    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass

    # Fallback: первый блок { ... } по балансу скобок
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


def _build_user_prompt(
    case_id: int,
    damage_sources: list[dict[str, Any]],
    damage_table: dict[str, Any],
    question_1_analysis: dict[str, Any] | None,
    text_fragments: list[dict[str, Any]],
) -> str:
    payload = {
        "case_id": case_id,
        "damage_sources": damage_sources,
        "damage_table": {
            "rows": (damage_table or {}).get("rows", []),
            "summary": (damage_table or {}).get("summary", {}),
            "warnings": (damage_table or {}).get("warnings", []),
        },
        "question_1_analysis": question_1_analysis,
        "text_fragments_by_damage_source": text_fragments,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _collect_text_fragments(
    damage_sources: list[dict[str, Any]],
    text_results: list[dict[str, Any]],
    max_chars: int,
) -> list[dict[str, Any]]:
    ids: set[int] = set()
    for d in damage_sources or []:
        if isinstance(d, dict):
            did = d.get("document_id")
            if did is not None:
                ids.add(int(did))
        elif isinstance(d, int):
            ids.add(d)

    by_id = {r.get("document_id"): r for r in text_results or [] if r.get("document_id") is not None}

    out: list[dict[str, Any]] = []
    for doc_id in sorted(ids):
        r = by_id.get(doc_id) or {}
        fn = r.get("filename") or ""
        text = r.get("text") or ""
        out.append(
            {
                "document_id": doc_id,
                "filename": fn,
                "text": _truncate(str(text), max_chars),
            }
        )
    return out


# Слишком общие «детали», которые GPT часто выдумывает вместо реальной номенклатуры
_GARBAGE_PART_NORMALIZED: frozenset[str] = frozenset(
    {
        "объект",
        "повреждение",
        "деталь",
        "узел",
        "элемент",
        "компонент",
        "часть",
    }
)


def _clean_spaces(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


def _validate_damage_with_reason(item: Any) -> tuple[bool, str | None]:
    """Проверка элемента normalized_damages; при отказе — причина для question_1_gpt_trace."""
    if not isinstance(item, dict):
        return False, "элемент не объект JSON"
    part = item.get("part")
    damage_type = item.get("damage_type")
    if not isinstance(part, str) or not isinstance(damage_type, str):
        return False, "нужны строковые поля part и damage_type"
    part_stripped = part.strip()
    if len(part_stripped) <= 2:
        return False, "слишком короткое наименование детали"
    if part_stripped.lower() in _GARBAGE_PART_NORMALIZED:
        return False, "слишком общее наименование детали (отброшено валидацией)"
    return True, None


def _q1a_row_display_and_key(item: dict[str, Any]) -> tuple[str, str, str]:
    """part, текст для UI, ключ сопоставления с веткой GPT."""
    part = _clean_spaces(str(item.get("part") or ""))
    dmg_type = _clean_spaces(str(item.get("damage_type") or ""))
    descs = item.get("descriptions") or []
    if isinstance(descs, list) and descs:
        desc_raw = "; ".join(_clean_spaces(str(d)) for d in descs if d)
    else:
        desc_raw = dmg_type
    pk = _canonical_part_key(part)
    dk = desc_raw.lower().strip()
    return part, desc_raw, f"{pk}\0{dk}"


def _gpt_row_display_and_key(item: dict[str, Any]) -> tuple[str, str, str]:
    part = _clean_spaces(str(item.get("part") or ""))
    dt = _clean_spaces(str(item.get("damage_type") or ""))
    desc_extra = _clean_spaces(str(item.get("description") or ""))
    desc_raw = _clean_spaces(f"{dt} {desc_extra}".strip())
    pk = _canonical_part_key(part)
    dk = desc_raw.lower().strip()
    return part, desc_raw, f"{pk}\0{dk}"


def _unmatched_q1a_after_gpt(
    q1a_nd: list[dict[str, Any]],
    gpt_kept: list[dict[str, Any]],
) -> list[dict[str, str]]:
    """
    Элементы question_1_analysis, для которых не нашлась пара в ответе GPT
    (по ключу деталь + нормализованное описание).
    """
    pool: list[dict[str, Any]] = [x for x in q1a_nd if isinstance(x, dict)]
    for g in gpt_kept:
        g_key = _gpt_row_display_and_key(g)[2]
        for i, q in enumerate(pool):
            if _q1a_row_display_and_key(q)[2] == g_key:
                pool.pop(i)
                break
    out: list[dict[str, str]] = []
    for q in pool:
        part, desc_raw, _k = _q1a_row_display_and_key(q)
        out.append(
            {
                "part": part,
                "damage_description": desc_raw,
                "reason": REASON_NOT_IN_GPT_NORMALIZED,
            }
        )
    return out


def _filter_normalized_damages(
    items: list[Any],
    *,
    case_id: int,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Валидные записи + отброшенные валидацией (для trace)."""
    out: list[dict[str, Any]] = []
    excluded: list[dict[str, str]] = []
    for raw in items:
        ok, reason = _validate_damage_with_reason(raw)
        if ok and isinstance(raw, dict):
            out.append(raw)
            continue
        if isinstance(raw, dict):
            part = _clean_spaces(str(raw.get("part") or ""))
            dt = _clean_spaces(str(raw.get("damage_type") or ""))
            de = _clean_spaces(str(raw.get("description") or ""))
            desc_raw = _clean_spaces(f"{dt} {de}".strip())
            excluded.append(
                {
                    "part": part or "—",
                    "damage_description": desc_raw or "—",
                    "reason": reason or "отброшено валидацией ответа GPT",
                }
            )
    dropped = len(items) - len(out)
    if dropped:
        logger.warning(
            "[case_id=%s] GPT normalized_damages: отброшено %s невалидных элементов из %s",
            case_id,
            dropped,
            len(items),
        )
    return out, excluded


def _build_question_1_gpt_trace(
    *,
    question_1_analysis: dict[str, Any] | None,
    damage_table: dict[str, Any],
    normalized_after_filter: list[dict[str, Any]],
    validation_excluded: list[dict[str, str]],
) -> dict[str, Any]:
    """
    Счётчики и строки, не попавшие в итоговый normalized_damages после ответа модели.
    input_candidates_count — число строк из question_1_analysis.normalized_damages (как правило совпадает с «после merge»);
    если анализа нет — число сырых строк damage_table.
    """
    q1a = question_1_analysis or {}
    nd = q1a.get("normalized_damages") if isinstance(q1a, dict) else None
    raw_rows = (damage_table or {}).get("rows") or []
    if isinstance(nd, list) and nd:
        input_candidates_count = len([x for x in nd if isinstance(x, dict)])
        q1a_list = [x for x in nd if isinstance(x, dict)]
    else:
        input_candidates_count = len(raw_rows) if isinstance(raw_rows, list) else 0
        q1a_list = []

    excluded: list[dict[str, str]] = list(validation_excluded)
    excluded.extend(_unmatched_q1a_after_gpt(q1a_list, normalized_after_filter))

    # Дубликаты ключей в excluded (валидация + unmatched) — оставляем оба для прозрачности или схлопываем?
    # Разные причины на одной детали редки; оставляем как есть.

    return {
        "input_candidates_count": input_candidates_count,
        "output_candidates_count": len(normalized_after_filter),
        "excluded_rows": excluded,
    }


def _apply_total_text_budget(
    text_fragments: list[dict[str, Any]],
    max_total_chars: int,
) -> list[dict[str, Any]]:
    """
    Ограничивает суммарный размер текста по всем фрагментам (символы в item[\"text\"]).
    Документы идут в порядке sorted(document_id); лишние отбрасываются целиком.
    """
    total = 0
    filtered: list[dict[str, Any]] = []
    for item in text_fragments:
        text = item.get("text") or ""
        if not isinstance(text, str):
            text = str(text)
        if total + len(text) > max_total_chars:
            break
        filtered.append(item)
        total += len(text)
    return filtered


def analyze_question_1_with_gpt(
    case_id: int,
    damage_table: dict[str, Any],
    damage_sources: list[dict[str, Any]],
    text_results: list[dict[str, Any]],
    question_1_analysis: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Вызывает GPT через ProxyAPI. Возвращает содержимое для result_json['question_1_gpt']
    (успех или {'error': ...} / пропуск без падения pipeline).
    """
    if not (settings.PROXYAPI_API_KEY or "").strip():
        logger.warning(
            "[case_id=%s] GPT Question 1 пропущен: PROXYAPI_API_KEY не задан",
            case_id,
        )
        return {
            "skipped": True,
            "reason": "PROXYAPI_API_KEY not configured",
        }

    logger.info("[case_id=%s] Запуск GPT-анализа Question 1", case_id)
    model = settings.PROXYAPI_MODEL
    logger.info("[case_id=%s] ProxyAPI model: %s", case_id, model)

    max_chars = max(1000, int(settings.PROXYAPI_MAX_TEXT_CHARS_PER_DOC))
    max_total = max(0, int(settings.PROXYAPI_MAX_TOTAL_TEXT_CHARS))
    text_fragments = _collect_text_fragments(damage_sources, text_results, max_chars)
    before_count = len(text_fragments)
    text_fragments = _apply_total_text_budget(text_fragments, max_total)
    if before_count > len(text_fragments):
        logger.warning(
            "[case_id=%s] Тексты для GPT обрезаны по суммарному лимиту: "
            "включено документов %s из %s (лимит символов текста: %s)",
            case_id,
            len(text_fragments),
            before_count,
            max_total,
        )

    user_prompt = _build_user_prompt(
        case_id,
        damage_sources or [],
        damage_table or {},
        question_1_analysis,
        text_fragments,
    )

    logger.info(
        "[case_id=%s] GPT input size: %s chars",
        case_id,
        len(user_prompt),
    )

    primary_temp = float(settings.PROXYAPI_TEMPERATURE_PRIMARY)
    fallback_temp = float(settings.PROXYAPI_TEMPERATURE_FALLBACK)
    use_fallback = bool(settings.PROXYAPI_TEMPERATURE_FALLBACK_ENABLED)

    attempts: list[tuple[float, str]] = [(primary_temp, "primary")]
    if (
        use_fallback
        and abs(fallback_temp - primary_temp) > 1e-9
    ):
        attempts.append((fallback_temp, "fallback"))

    last_raw_preview: str | None = None

    for temp, label in attempts:
        logger.info(
            "[case_id=%s] ProxyAPI temperature=%s (%s)",
            case_id,
            temp,
            label,
        )
        try:
            api_response = send_anonymized_chat(
                case_id,
                SYSTEM_PROMPT_Q1,
                user_prompt,
                model=model,
                temperature=temp,
            )
        except (ProxyAPIError, PiiLeakError, PrivacyConfigError) as e:
            logger.error("[case_id=%s] Ошибка ProxyAPI (%s): %s", case_id, label, e)
            return {"error": str(e)}

        choices = api_response.get("choices") or []
        if not choices:
            logger.error("[case_id=%s] ProxyAPI: пустой choices (%s)", case_id, label)
            if label == "fallback" or len(attempts) == 1:
                return {"error": "ProxyAPI: empty choices"}
            continue

        message = (choices[0] or {}).get("message") or {}
        content = message.get("content")
        if isinstance(content, list):
            content = "".join(
                (p.get("text") or "") if isinstance(p, dict) else str(p) for p in content
            )
        raw_text = content if isinstance(content, str) else str(content or "")

        parsed = _extract_json_object(raw_text)
        if not parsed:
            last_raw_preview = raw_text[:500].replace("\n", " ")
            logger.warning(
                "[case_id=%s] JSON от GPT не разобран (temperature=%s, %s), длина ответа %s",
                case_id,
                temp,
                label,
                len(raw_text),
            )
            if label == "fallback" or len(attempts) == 1:
                return {
                    "error": "Invalid JSON from GPT",
                    "raw_preview": last_raw_preview,
                }
            continue

        raw_normalized = parsed.get("normalized_damages")
        if not isinstance(raw_normalized, list):
            raw_normalized = []

        normalized, validation_excluded = _filter_normalized_damages(
            raw_normalized, case_id=case_id
        )
        normalized = collapse_gpt_normalized_damages(normalized)

        trace_payload = _build_question_1_gpt_trace(
            question_1_analysis=question_1_analysis,
            damage_table=damage_table or {},
            normalized_after_filter=normalized,
            validation_excluded=validation_excluded,
        )

        need_retry_validation = (
            label == "primary"
            and len(attempts) > 1
            and not normalized
            and raw_normalized
        )
        if need_retry_validation:
            logger.warning(
                "[case_id=%s] После валидации список пуст — повтор с temperature=fallback (%s)",
                case_id,
                fallback_temp,
            )
            continue

        if not normalized and raw_normalized:
            logger.warning(
                "[case_id=%s] После валидации normalized_damages пуст (все элементы отброшены)",
                case_id,
            )

        final_answer = parsed.get("final_answer")
        if not isinstance(final_answer, str):
            final_answer = str(final_answer or "")

        summary = {"total_damages": len(normalized)}

        result = {
            "normalized_damages": normalized,
            "final_answer": final_answer,
            "summary": summary,
            "temperature_used": temp,
            "temperature_attempt": label,
            "trace": trace_payload,
        }

        logger.info(
            "[case_id=%s] GPT-анализ завершён: %s нормализованных повреждений (temperature=%s, %s); "
            "trace input=%s output=%s excluded=%s",
            case_id,
            len(normalized),
            temp,
            label,
            trace_payload.get("input_candidates_count"),
            trace_payload.get("output_candidates_count"),
            len(trace_payload.get("excluded_rows") or []),
        )
        return result

    return {
        "error": "Invalid JSON from GPT",
        "raw_preview": last_raw_preview or "",
    }
