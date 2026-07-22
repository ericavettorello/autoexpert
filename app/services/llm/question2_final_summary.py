"""
Question 2: связный финальный текст на основе уже готового question_2_analysis.

Если GPT недоступен или отвечает некорректно, модуль строит пригодный fallback-ответ
на основе уже рассчитанной таблицы решений.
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

SYSTEM_PROMPT_Q2_FINAL = """Ты — помощник по формулировке выводов по Вопросу 2 автотехнической экспертизы.

На входе уже есть таблица решений по каждому повреждению: related / not_related / undetermined с причинами.

Задача: сформулировать связный экспертный ответ на Вопрос 2:
«Какие повреждения получило ТС потерпевшего при обстоятельствах, указанных в заявлении, документах органов и иных документах об обстоятельствах?»

ЗАПРЕЩЕНО:
- пересказывать Вопрос 1 без привязки к классификации
- обсуждать вину и наказание
- добавлять повреждения, которых нет во входной таблице rows
- выдумывать факты вне переданных reason/decision

Если данных мало — честно укажи это в final_answer.

Верни СТРОГО JSON:
{
  "final_answer": "строка — развёрнутый связный вывод",
  "short_answer": "строка — краткая формулировка (1–3 предложения)",
  "summary": {
    "related_count": число,
    "not_related_count": число,
    "undetermined_count": число
  }
}

Числа в summary должны совпадать с подсчётом по переданным rows (если передан block summary — используй его как эталон).
"""


def _fallback_summary(question_2_analysis: dict[str, Any]) -> dict[str, int]:
    s = question_2_analysis.get("summary") or {}
    if isinstance(s, dict):
        return {
            "related_count": int(s.get("related_count", 0)),
            "not_related_count": int(s.get("not_related_count", 0)),
            "undetermined_count": int(s.get("undetermined_count", 0)),
        }

    rows = question_2_analysis.get("rows") or []
    if not isinstance(rows, list):
        return {
            "related_count": 0,
            "not_related_count": 0,
            "undetermined_count": 0,
        }

    related_count = sum(
        1 for x in rows if isinstance(x, dict) and x.get("decision") == "related"
    )
    not_related_count = sum(
        1 for x in rows if isinstance(x, dict) and x.get("decision") == "not_related"
    )
    undetermined_count = sum(
        1 for x in rows if isinstance(x, dict) and x.get("decision") == "undetermined"
    )

    return {
        "related_count": related_count,
        "not_related_count": not_related_count,
        "undetermined_count": undetermined_count,
    }


def _collect_parts_by_decision(
    rows: list[dict[str, Any]],
    decision: str,
    limit: int = 7,
) -> list[str]:
    parts: list[str] = []
    seen: set[str] = set()

    for row in rows:
        if not isinstance(row, dict):
            continue
        if row.get("decision") != decision:
            continue

        part = str(row.get("part") or "").strip()
        damage_type = str(row.get("damage_type") or "").strip()

        if not part:
            continue

        label = f"{part} ({damage_type})" if damage_type else part
        key = label.lower()
        if key in seen:
            continue

        seen.add(key)
        parts.append(label)

        if len(parts) >= limit:
            break

    return parts


def _format_parts_list(parts: list[str]) -> str:
    if not parts:
        return ""
    if len(parts) == 1:
        return parts[0]
    return ", ".join(parts[:-1]) + " и " + parts[-1]


def _build_question_2_fallback_text(
    rows: list[dict[str, Any]],
    summary: dict[str, int],
    *,
    reason_prefix: str | None = None,
) -> dict[str, Any]:
    related_parts = _collect_parts_by_decision(rows, "related")
    not_related_parts = _collect_parts_by_decision(rows, "not_related")
    undetermined_parts = _collect_parts_by_decision(rows, "undetermined")

    related_count = summary["related_count"]
    not_related_count = summary["not_related_count"]
    undetermined_count = summary["undetermined_count"]

    intro = (
        "По результатам автоматического сопоставления повреждений с обстоятельствами ДТП "
        "установлено следующее."
    )

    blocks: list[str] = [intro]

    if related_count > 0:
        text = (
            f"К повреждениям, отнесённым к обстоятельствам рассматриваемого ДТП, "
            f"отнесены {related_count} поз."
        )
        if related_parts:
            text += f" В их числе: {_format_parts_list(related_parts)}."
        blocks.append(text)

    if not_related_count > 0:
        text = (
            f"К повреждениям, не отнесённым к обстоятельствам рассматриваемого ДТП, "
            f"отнесены {not_related_count} поз."
        )
        if not_related_parts:
            text += f" В их числе: {_format_parts_list(not_related_parts)}."
        blocks.append(text)

    if undetermined_count > 0:
        text = (
            f"По {undetermined_count} поз. невозможно сделать однозначный вывод "
            f"об относимости к обстоятельствам ДТП по имеющимся материалам."
        )
        if undetermined_parts:
            text += f" Примеры: {_format_parts_list(undetermined_parts)}."
        blocks.append(text)

    if related_count == 0 and not_related_count == 0 and undetermined_count == 0:
        blocks.append("По представленным данным классификация повреждений не выполнена.")

    if reason_prefix:
        blocks.append(reason_prefix)

    final_answer = " ".join(blocks).strip()

    short_parts: list[str] = [
        f"относимых — {related_count}",
        f"неотносимых — {not_related_count}",
        f"неопределённых — {undetermined_count}",
    ]
    short_answer = "По Вопросу 2: " + ", ".join(short_parts) + "."

    return {
        "final_answer": final_answer,
        "short_answer": short_answer,
        "summary": summary,
    }


def _compact_rows_for_prompt(rows: list[dict[str, Any]], max_reason_len: int = 300) -> list[dict[str, Any]]:
    compact: list[dict[str, Any]] = []

    for row in rows:
        if not isinstance(row, dict):
            continue

        reason = str(row.get("reason") or "").strip()
        if len(reason) > max_reason_len:
            reason = reason[:max_reason_len] + "…"

        ev = row.get("evidence_sources")
        if not isinstance(ev, list):
            ev = []

        compact.append(
            {
                "part": str(row.get("part") or "").strip(),
                "damage_type": str(row.get("damage_type") or "").strip(),
                "decision": str(row.get("decision") or "").strip(),
                "reason": reason,
                "confidence": row.get("confidence"),
                "evidence_sources": ev,
            }
        )

    return compact


def build_question_2_final_summary(
    case_id: int,
    question_2_analysis: dict[str, Any],
) -> dict[str, Any]:
    """
    Строит question_2_final из question_2_analysis.
    """
    if question_2_analysis.get("error") and not question_2_analysis.get("rows"):
        err = str(question_2_analysis.get("error") or "unknown")
        logger.warning("[case_id=%s] Question 2 final: нет анализа (%s)", case_id, err)

        empty_summary = {
            "related_count": 0,
            "not_related_count": 0,
            "undetermined_count": 0,
        }

        return {
            "final_answer": (
                "Анализ Вопроса 2 не выполнен из-за ошибки на предыдущем шаге. "
                "Рекомендуется повторить запуск анализа."
            ),
            "short_answer": "Данные для формирования вывода по Вопросу 2 недоступны.",
            "summary": empty_summary,
            "error": err,
            "ai_status": "error",
            "fallback_used": True,
            "expert_notice": (
                "AI-формулировка Вопроса 2 не была успешно построена. "
                "Используется резервный ответ системы. Рекомендуется повторить анализ."
            ),
        }

    rows = question_2_analysis.get("rows") or []
    if not isinstance(rows, list):
        rows = []

    ref_summary = _fallback_summary(question_2_analysis)

    if not rows:
        logger.info("[case_id=%s] Question 2 final: пустые rows — краткий ответ", case_id)
        return {
            "final_answer": "Повреждения для сопоставления с обстоятельствами ДТП не представлены.",
            "short_answer": "Нет данных по повреждениям для Вопроса 2.",
            "summary": ref_summary,
            "ai_status": "not_used",
            "fallback_used": True,
            "expert_notice": (
                "AI-формулировка не выполнялась, так как отсутствуют строки анализа Question 2."
            ),
        }

    if not (settings.PROXYAPI_API_KEY or "").strip():
        logger.warning("[case_id=%s] Question 2 final: пропуск GPT", case_id)
        fallback = _build_question_2_fallback_text(
            rows,
            ref_summary,
            reason_prefix=(
                "AI-формулировка вывода по Вопросу 2 не выполнена, "
                "поскольку не настроен ключ внешнего AI-сервиса. "
                "Рекомендуется повторить анализ после настройки AI."
            ),
        )
        fallback["skipped"] = True
        fallback["ai_status"] = "skipped"
        fallback["fallback_used"] = True
        fallback["expert_notice"] = (
            "AI-формулировка Вопроса 2 не выполнена. "
            "Использован резервный автоматический вывод. "
            "Рекомендуется повторить анализ после восстановления доступа к AI."
        )
        return fallback

    compact_rows = _compact_rows_for_prompt(rows)

    user_prompt = json.dumps(
        {
            "case_id": case_id,
            "question_2_analysis": {
                "rows": compact_rows,
                "summary": ref_summary,
            },
        },
        ensure_ascii=False,
        indent=2,
    )

    logger.info(
        "[case_id=%s] Question 2 final summary: строк %s, размер prompt %s симв.",
        case_id,
        len(rows),
        len(user_prompt),
    )

    try:
        api = send_anonymized_chat(
            case_id,
            SYSTEM_PROMPT_Q2_FINAL,
            user_prompt,
            model=settings.PROXYAPI_MODEL,
            temperature=float(settings.PROXYAPI_TEMPERATURE_PRIMARY),
        )
    except (ProxyAPIError, PiiLeakError, PrivacyConfigError) as e:
        logger.error("[case_id=%s] Ошибка Question 2 final: %s", case_id, e)
        fallback = _build_question_2_fallback_text(
            rows,
            ref_summary,
            reason_prefix=(
                "AI-формулировка вывода по Вопросу 2 не выполнена из-за ошибки внешнего AI-сервиса. "
                "Используется резервный вывод. Рекомендуется повторить анализ."
            ),
        )
        fallback["error"] = str(e)
        fallback["ai_status"] = "error"
        fallback["fallback_used"] = True
        fallback["expert_notice"] = (
            "При построении AI-вывода по Вопросу 2 возникла ошибка. "
            "Использован резервный автоматический вывод. "
            "Рекомендуется повторный запуск анализа."
        )
        return fallback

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
        logger.error("[case_id=%s] Question 2 final: невалидный JSON", case_id)
        fallback = _build_question_2_fallback_text(
            rows,
            ref_summary,
            reason_prefix=(
                "AI-формулировка вывода по Вопросу 2 не выполнена, "
                "так как сервис вернул невалидный ответ. "
                "Используется резервный вывод. Рекомендуется повторить анализ."
            ),
        )
        fallback["error"] = "Invalid JSON from GPT"
        fallback["raw_preview"] = content[:400].replace("\n", " ")
        fallback["ai_status"] = "error"
        fallback["fallback_used"] = True
        fallback["expert_notice"] = (
            "AI-вывод по Вопросу 2 не был корректно сформирован. "
            "Использован резервный автоматический вывод. "
            "Рекомендуется повторный запуск анализа."
        )
        return fallback

    final_answer = str(parsed.get("final_answer") or "").strip()
    short_answer = str(parsed.get("short_answer") or "").strip()

    fallback_text = _build_question_2_fallback_text(rows, ref_summary)

    if len(final_answer) < 30:
        final_answer = fallback_text["final_answer"]

    if len(short_answer) < 10:
        short_answer = fallback_text["short_answer"]

    # Используем эталон из таблицы question_2_analysis, а не арифметику модели
    summary = ref_summary

    out = {
        "final_answer": final_answer,
        "short_answer": short_answer,
        "summary": summary,
        "ai_status": "ok",
        "fallback_used": False,
        "expert_notice": None,
    }

    logger.info("[case_id=%s] Question 2 final готов", case_id)
    return out
