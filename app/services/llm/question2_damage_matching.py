"""
Question 2: сопоставление повреждений (Q1) с обстоятельствами ДТП (accident_context).

Не отвечает на Question 1 заново; не обсуждает вину.
"""

from __future__ import annotations

import json
import re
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

# Допустимые значения evidence_sources из ответа GPT (остальное отбрасывается в _normalize_matching_result)
Q2_EVIDENCE_SOURCES_ALLOWED: frozenset[str] = frozenset(
    {"circumstance_sources", "damage_sources", "photo_sources"}
)

# Пост-коррекция confidence после ответа GPT (мультипликаторы < 1)
Q2_CONF_HINT_SUSPICIOUS_FACTOR: float = 0.93
Q2_CONF_HINT_WEAK_DESC_FACTOR: float = 0.93
Q2_CONF_HINT_PART_SUBSTR_MIN_LEN: int = 4

# Максимум элементов vision_photo_damages в payload Question 2
Q2_VISION_PHOTO_DAMAGES_MAX_ITEMS: int = 30

# Fallback damage_type из damage_table (ячейка часто длинная и с «хвостами» через ;)
Q2_DAMAGE_TABLE_DESC_MAX_CHARS: int = 120

SYSTEM_PROMPT_Q2_MATCHING = """Ты — аналитик материалов автотехнической экспертизы по Вопросу 2.

Вопрос 2 (смысл): какие повреждения ТС потерпевшего относятся к обстоятельствам ДТП, описанным в заявлении, документах органов и иных документах об обстоятельствах.

Твоя задача: для КАЖДОГО повреждения из переданного списка candidates выбрать классификацию относительно обстоятельств ДТП.

ЗАПРЕЩЕНО:
- заново перечислять все повреждения без решения (decision) по каждому из candidates
- отвечать на Вопрос 1 как на перечень без привязки к ДТП
- обсуждать вину, наказание, страховую оценку
- выходить за пределы переданных данных; при нехватке данных — decision: "undetermined"

Используй:
- accident_context — основной контекст обстоятельств (зона удара, тип события, стороны и т.д.)
- candidates — список повреждений для классификации (каждая строка должна получить ровно одну запись в rows с тем же part и damage_type)
- validation_hints — снижай уверенность, если повреждение было отмечено как suspicious / duplicate / OCR; не меняй part из candidates
- vision_photo_damages — дополнительное подтверждение согласованности с видимыми повреждениями (если массив пуст — игнорируй)

Верни СТРОГО JSON:
{
  "rows": [
    {
      "part": "строка",
      "damage_type": "строка",
      "decision": "related" | "not_related" | "undetermined",
      "reason": "строка",
      "confidence": 0.0,
      "evidence_sources": ["circumstance_sources", "damage_sources", "photo_sources"]
    }
  ],
  "summary": {
    "related_count": 0,
    "not_related_count": 0,
    "undetermined_count": 0
  }
}

decision:
- related — повреждение логично следует из описанных обстоятельств / зоны контакта
- not_related — явно не согласуется с описанными обстоятельствами (без фантазий)
- undetermined — данных недостаточно

confidence: число от 0 до 1. evidence_sources — только литералы из трёх: circumstance_sources, damage_sources, photo_sources (подмножество, без других строк)."""


def _collect_damage_candidates(
    question_1_gpt: dict[str, Any] | None,
    question_1_analysis: dict[str, Any] | None,
    damage_table: dict[str, Any] | None,
) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(part: str, dmg: str) -> None:
        p, d = part.strip(), dmg.strip()
        if len(p) <= 2 or not d:
            return
        key = (p.lower(), d.lower())
        if key in seen:
            return
        seen.add(key)
        out.append({"part": p, "damage_type": d})

    q1g = question_1_gpt or {}
    if not q1g.get("error") and not q1g.get("skipped"):
        for item in q1g.get("normalized_damages") or []:
            if isinstance(item, dict):
                add(str(item.get("part") or ""), str(item.get("damage_type") or ""))

    if not out:
        q1a = question_1_analysis or {}
        for item in q1a.get("normalized_damages") or []:
            if isinstance(item, dict):
                add(str(item.get("part") or ""), str(item.get("damage_type") or ""))

    if not out:
        for row in (damage_table or {}).get("rows") or []:
            if isinstance(row, dict):
                add(
                    str(row.get("part_name") or ""),
                    _damage_type_from_damage_table_cell(row.get("damage_description")),
                )

    return out


def _truncate_text(s: Any, max_len: int) -> str:
    t = str(s or "").strip()
    if max_len <= 0 or len(t) <= max_len:
        return t
    return t[: max_len - 1].rstrip() + "…"


def _damage_type_from_damage_table_cell(raw: Any, *, max_len: int | None = None) -> str:
    """
    Короткий damage_type для fallback из damage_table.rows.

    - до первой «;» отбрасываются типичные хвосты таблиц;
    - берутся первые 1–2 фразы по запятой;
    - пробелы схлопываются, итог не длиннее Q2_DAMAGE_TABLE_DESC_MAX_CHARS.
    """
    cap = max_len if max_len is not None else Q2_DAMAGE_TABLE_DESC_MAX_CHARS
    s = str(raw or "").strip()
    if not s:
        return ""
    head = s.split(";")[0].strip()
    if not head:
        return ""
    phrases = [p.strip() for p in head.split(",") if p.strip()]
    if len(phrases) >= 2:
        merged = f"{phrases[0]}, {phrases[1]}"
    elif phrases:
        merged = phrases[0]
    else:
        merged = head
    merged = re.sub(r"\s+", " ", merged).strip()
    return _truncate_text(merged, cap)


def _compact_validation_hints(
    damage_validation: dict[str, Any] | None,
    *,
    max_weak_items: int = 12,
    max_suspicious_items: int = 12,
    max_ocr_items: int = 6,
    max_desc_chars: int = 120,
    max_part_chars: int = 80,
    max_ocr_chars: int = 50,
) -> dict[str, Any]:
    if not damage_validation or damage_validation.get("error"):
        return {}
    suspicious: list[str] = []
    for x in (damage_validation.get("suspicious_entries") or [])[: max_suspicious_items * 2]:
        if isinstance(x, dict) and x.get("part"):
            suspicious.append(_truncate_text(x.get("part"), max_part_chars))
    suspicious = suspicious[:max_suspicious_items]

    weak: list[dict[str, Any]] = []
    for x in (damage_validation.get("weak_descriptions") or [])[: max_weak_items * 2]:
        if isinstance(x, dict):
            weak.append(
                {
                    "part": _truncate_text(x.get("part"), max_part_chars),
                    "description": _truncate_text(x.get("description"), max_desc_chars),
                }
            )
    weak = weak[:max_weak_items]

    ocr: list[str] = []
    for x in (damage_validation.get("ocr_artifacts") or [])[: max_ocr_items * 2]:
        if isinstance(x, dict):
            ocr.append(_truncate_text(x.get("text"), max_ocr_chars))
    ocr = ocr[:max_ocr_items]

    return {
        "suspicious_parts": suspicious,
        "weak_descriptions": weak,
        "ocr_snippets": ocr,
        "duplicate_groups": len(damage_validation.get("possible_duplicates") or []),
        "contradictions": len(damage_validation.get("contradictions") or []),
    }


def _accident_context_for_q2_prompt(
    accident_context: dict[str, Any],
    *,
    source_summary_max: int,
    other_string_max: int,
    list_item_max_chars: int,
    max_list_items: int,
) -> dict[str, Any]:
    """Копия полей для Q2 без служебных ключей + усечение длинных строк/списков."""
    raw = {
        k: v
        for k, v in accident_context.items()
        if k not in ("extraction_method", "error", "raw_preview")
    }
    out: dict[str, Any] = {}
    for key, val in raw.items():
        if key == "source_summary":
            out[key] = _truncate_text(val, source_summary_max)
        elif key in ("collision_type", "impact_zone", "movement_context"):
            out[key] = _truncate_text(val, other_string_max)
        elif key in ("mentioned_sides", "possibly_affected_parts") and isinstance(val, list):
            items = [
                _truncate_text(x, list_item_max_chars)
                for x in val
                if isinstance(x, str) and x.strip()
            ][:max_list_items]
            out[key] = items
        elif key in ("source_documents", "used_source_documents") and isinstance(val, list):
            nums: list[int] = []
            for x in val:
                if isinstance(x, bool):
                    continue
                if isinstance(x, int):
                    nums.append(x)
                elif isinstance(x, float) and x == int(x):
                    nums.append(int(x))
                elif isinstance(x, str) and x.strip().removeprefix("-").isdigit():
                    nums.append(int(x.strip()))
            out[key] = nums[:80]
        else:
            out[key] = val
    return out


def _vision_photo_damages_for_prompt(
    items: list[Any],
    *,
    max_items: int,
    part_max: int,
    damage_type_max: int,
) -> list[dict[str, Any]]:
    cap = min(max(0, max_items), Q2_VISION_PHOTO_DAMAGES_MAX_ITEMS)
    out: list[dict[str, Any]] = []
    # Поддержка двух форматов vision_analysis:
    # 1) старый: [{part, damage_type, confidence}, ...]
    # 2) новый: [{document_id, filename, findings:[{part, damage_type, confidence, ...}]}, ...]
    for x in items or []:
        if not isinstance(x, dict):
            continue
        nested = x.get("findings")
        if isinstance(nested, list):
            for f in nested:
                if not isinstance(f, dict):
                    continue
                try:
                    conf = float(f.get("confidence"))
                    conf = max(0.0, min(1.0, conf))
                except (TypeError, ValueError):
                    conf = 0.0
                out.append(
                    {
                        "part": _truncate_text(f.get("part"), part_max),
                        "damage_type": _truncate_text(f.get("damage_type"), damage_type_max),
                        "confidence": round(conf, 3),
                    }
                )
                if len(out) >= cap:
                    return out
            continue

        try:
            conf = float(x.get("confidence"))
            conf = max(0.0, min(1.0, conf))
        except (TypeError, ValueError):
            conf = 0.0
        out.append(
            {
                "part": _truncate_text(x.get("part"), part_max),
                "damage_type": _truncate_text(x.get("damage_type"), damage_type_max),
                "confidence": round(conf, 3),
            }
        )
        if len(out) >= cap:
            return out
    return out


def _match_key(
    part: str,
    damage_type: str,
    part_max: int,
    damage_type_max: int,
) -> tuple[str, str]:
    """Ключ сопоставления Q2; при part_max/damage_type_max <= 0 усечения нет."""
    p, d = str(part or "").strip(), str(damage_type or "").strip()
    if part_max > 0:
        p = _truncate_text(p, part_max)
    if damage_type_max > 0:
        d = _truncate_text(d, damage_type_max)
    return (p.lower(), d.lower())


def _candidates_for_q2_prompt(
    candidates: list[dict[str, str]],
    *,
    part_max: int,
    damage_type_max: int,
) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for c in candidates:
        p = str(c.get("part") or "").strip()
        d = str(c.get("damage_type") or "").strip()
        if part_max > 0:
            p = _truncate_text(p, part_max)
        if damage_type_max > 0:
            d = _truncate_text(d, damage_type_max)
        out.append({"part": p, "damage_type": d})
    return out


def _build_q2_matching_payload_tier(
    case_id: int,
    accident_context: dict[str, Any],
    candidates: list[dict[str, str]],
    damage_validation: dict[str, Any] | None,
    photo_damages_raw: list[Any],
    *,
    vision_max_items: int,
    vision_part_max: int,
    vision_dt_max: int,
    acc_summary_max: int,
    acc_other_max: int,
    acc_list_max_items: int,
    acc_list_item_max: int,
    hint_weak: int,
    hint_susp: int,
    hint_ocr_n: int,
    hint_desc: int,
    hint_part: int,
    hint_ocr_chars: int,
    cand_part_max: int,
    cand_dt_max: int,
    include_hints: bool,
    indent: int | None,
    compact_separators: bool,
) -> str:
    hints: dict[str, Any] = (
        _compact_validation_hints(
            damage_validation,
            max_weak_items=hint_weak,
            max_suspicious_items=hint_susp,
            max_ocr_items=hint_ocr_n,
            max_desc_chars=hint_desc,
            max_part_chars=hint_part,
            max_ocr_chars=hint_ocr_chars,
        )
        if include_hints
        else {}
    )
    payload = {
        "case_id": case_id,
        "accident_context": _accident_context_for_q2_prompt(
            accident_context,
            source_summary_max=acc_summary_max,
            other_string_max=acc_other_max,
            list_item_max_chars=acc_list_item_max,
            max_list_items=acc_list_max_items,
        ),
        "candidates": _candidates_for_q2_prompt(
            candidates, part_max=cand_part_max, damage_type_max=cand_dt_max
        ),
        "validation_hints": hints,
        "vision_photo_damages": _vision_photo_damages_for_prompt(
            photo_damages_raw,
            max_items=vision_max_items,
            part_max=vision_part_max,
            damage_type_max=vision_dt_max,
        ),
    }
    if compact_separators:
        return json.dumps(payload, ensure_ascii=False, indent=indent, separators=(",", ":"))
    return json.dumps(payload, ensure_ascii=False, indent=indent)


def _q2_user_prompt_under_cap(
    case_id: int,
    accident_context: dict[str, Any],
    candidates: list[dict[str, str]],
    damage_validation: dict[str, Any] | None,
    photo_damages_raw: list[Any],
    max_chars: int,
) -> tuple[str, bool, int, int]:
    """
    Собирает JSON user prompt с ужатием по уровням до max_chars.
    Возвращает (user_prompt, truncated_flag, match_part_max, match_damage_type_max).
    Лимиты 0 — в промпте полные part/damage_type; иначе те же усечения нужны в _normalize_matching_result.
    """
    if max_chars <= 0:
        max_chars = 50_000

    tiers: list[dict[str, Any]] = [
        {
            "vision_max_items": 40,
            "vision_part_max": 280,
            "vision_dt_max": 280,
            "acc_summary_max": 14_000,
            "acc_other_max": 4_000,
            "acc_list_max_items": 60,
            "acc_list_item_max": 200,
            "hint_weak": 24,
            "hint_susp": 24,
            "hint_ocr_n": 12,
            "hint_desc": 240,
            "hint_part": 120,
            "hint_ocr_chars": 80,
            "cand_part_max": 0,
            "cand_dt_max": 0,
            "include_hints": True,
            "indent": 2,
            "compact_separators": False,
        },
        {
            "vision_max_items": 18,
            "vision_part_max": 180,
            "vision_dt_max": 180,
            "acc_summary_max": 9_000,
            "acc_other_max": 2_500,
            "acc_list_max_items": 45,
            "acc_list_item_max": 160,
            "hint_weak": 8,
            "hint_susp": 8,
            "hint_ocr_n": 4,
            "hint_desc": 100,
            "hint_part": 64,
            "hint_ocr_chars": 40,
            "cand_part_max": 0,
            "cand_dt_max": 0,
            "include_hints": True,
            "indent": 2,
            "compact_separators": False,
        },
        {
            "vision_max_items": 8,
            "vision_part_max": 140,
            "vision_dt_max": 140,
            "acc_summary_max": 5_000,
            "acc_other_max": 1_800,
            "acc_list_max_items": 35,
            "acc_list_item_max": 120,
            "hint_weak": 6,
            "hint_susp": 6,
            "hint_ocr_n": 3,
            "hint_desc": 80,
            "hint_part": 56,
            "hint_ocr_chars": 36,
            "cand_part_max": 0,
            "cand_dt_max": 0,
            "include_hints": True,
            "indent": 2,
            "compact_separators": False,
        },
        {
            "vision_max_items": 0,
            "vision_part_max": 120,
            "vision_dt_max": 120,
            "acc_summary_max": 3_500,
            "acc_other_max": 1_200,
            "acc_list_max_items": 28,
            "acc_list_item_max": 100,
            "hint_weak": 0,
            "hint_susp": 0,
            "hint_ocr_n": 0,
            "hint_desc": 100,
            "hint_part": 60,
            "hint_ocr_chars": 40,
            "cand_part_max": 0,
            "cand_dt_max": 0,
            "include_hints": False,
            "indent": None,
            "compact_separators": True,
        },
    ]

    user_prompt = ""
    for ti, tier in enumerate(tiers):
        user_prompt = _build_q2_matching_payload_tier(
            case_id,
            accident_context,
            candidates,
            damage_validation,
            photo_damages_raw,
            **tier,
        )
        if len(user_prompt) <= max_chars:
            # ti > 0 — уже применено ужатие относительно «полного» первого уровня
            return user_prompt, ti > 0, int(tier["cand_part_max"]), int(tier["cand_dt_max"])

    truncated = True
    last = dict(tiers[-1])
    match_pm, match_dm = int(last["cand_part_max"]), int(last["cand_dt_max"])
    summary_cap = int(last["acc_summary_max"])
    while summary_cap >= 200 and len(user_prompt) > max_chars:
        summary_cap = max(200, int(summary_cap * 0.75))
        last["acc_summary_max"] = summary_cap
        user_prompt = _build_q2_matching_payload_tier(
            case_id,
            accident_context,
            candidates,
            damage_validation,
            photo_damages_raw,
            **last,
        )

    mp, md = match_pm, match_dm
    if len(user_prompt) > max_chars and mp <= 0 and md <= 0:
        mp, md = 4000, 4000
    while len(user_prompt) > max_chars and (mp > 48 or md > 48):
        if mp > 48:
            mp = max(48, int(mp * 0.88))
        if md > 48:
            md = max(48, int(md * 0.88))
        last["cand_part_max"] = mp
        last["cand_dt_max"] = md
        user_prompt = _build_q2_matching_payload_tier(
            case_id,
            accident_context,
            candidates,
            damage_validation,
            photo_damages_raw,
            **last,
        )

    match_pm, match_dm = int(last["cand_part_max"]), int(last["cand_dt_max"])

    if len(user_prompt) > max_chars:
        logger.warning(
            "[case_id=%s] Question 2 matching: prompt %s симв. > лимита %s после ужатия; возможен отказ API",
            case_id,
            len(user_prompt),
            max_chars,
        )
        truncated = True

    return user_prompt, truncated, match_pm, match_dm


def _normalize_matching_result(
    parsed: dict[str, Any] | None,
    candidates: list[dict[str, str]],
    *,
    match_part_max: int = 0,
    match_damage_type_max: int = 0,
) -> dict[str, Any]:
    valid_decisions = {"related", "not_related", "undetermined"}
    rows_out: list[dict[str, Any]] = []

    raw_rows = (parsed or {}).get("rows") if isinstance(parsed, dict) else None
    if not isinstance(raw_rows, list):
        raw_rows = []

    by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for r in raw_rows:
        if not isinstance(r, dict):
            continue
        part = str(r.get("part") or "").strip()
        dt = str(r.get("damage_type") or "").strip()
        if len(part) <= 2 or not dt:
            continue
        dec = str(r.get("decision") or "").strip().lower()
        if dec not in valid_decisions:
            dec = "undetermined"
        conf = r.get("confidence")
        try:
            c = float(conf) if conf is not None else 0.5
            c = max(0.0, min(1.0, c))
        except (TypeError, ValueError):
            c = 0.5
        ev = r.get("evidence_sources")
        if not isinstance(ev, list):
            ev = []
        # Только: circumstance_sources | damage_sources | photo_sources
        ev = [x for x in ev if isinstance(x, str) and x in Q2_EVIDENCE_SOURCES_ALLOWED]
        mk = _match_key(part, dt, match_part_max, match_damage_type_max)
        by_key[mk] = {
            "part": part,
            "damage_type": dt,
            "decision": dec,
            "reason": str(r.get("reason") or "").strip() or "—",
            "confidence": round(c, 3),
            "evidence_sources": ev,
        }

    for cand in candidates:
        key = _match_key(cand["part"], cand["damage_type"], match_part_max, match_damage_type_max)
        if key in by_key:
            row = dict(by_key[key])
            row["part"] = cand["part"]
            row["damage_type"] = cand["damage_type"]
            rows_out.append(row)
        else:
            rows_out.append(
                {
                    "part": cand["part"],
                    "damage_type": cand["damage_type"],
                    "decision": "undetermined",
                    "reason": "Нет ответа модели для этой строки",
                    "confidence": 0.0,
                    "evidence_sources": [],
                }
            )

    rel = sum(1 for x in rows_out if x["decision"] == "related")
    nrel = sum(1 for x in rows_out if x["decision"] == "not_related")
    und = sum(1 for x in rows_out if x["decision"] == "undetermined")

    return {
        "rows": rows_out,
        "summary": {
            "related_count": rel,
            "not_related_count": nrel,
            "undetermined_count": und,
        },
    }


def _q2_part_matches_hint_set(part: str, parts_norm: set[str]) -> bool:
    """Совпадение part с множеством из validation (регистр + вложенность для длинных строк)."""
    p = str(part or "").strip().lower()
    if not p:
        return False
    if p in parts_norm:
        return True
    m = Q2_CONF_HINT_PART_SUBSTR_MIN_LEN
    for s in parts_norm:
        if len(s) >= m and s in p:
            return True
        if len(p) >= m and p in s:
            return True
    return False


def _adjust_q2_confidence_for_validation_hints(
    rows: list[dict[str, Any]],
    damage_validation: dict[str, Any] | None,
) -> None:
    """
    Пост-обработка: понижает confidence по suspicious_entries / weak_descriptions (decision не меняется).
    Итог всегда в [0, 1].
    """
    if not damage_validation or damage_validation.get("error"):
        return

    suspicious_norm: set[str] = set()
    for x in damage_validation.get("suspicious_entries") or []:
        if isinstance(x, dict) and x.get("part"):
            suspicious_norm.add(str(x["part"]).strip().lower())

    weak_parts_norm: set[str] = set()
    for x in damage_validation.get("weak_descriptions") or []:
        if isinstance(x, dict) and x.get("part"):
            weak_parts_norm.add(str(x["part"]).strip().lower())

    for row in rows:
        if not isinstance(row, dict):
            continue
        part = str(row.get("part") or "")
        try:
            c = float(row.get("confidence", 0))
        except (TypeError, ValueError):
            c = 0.0
        c = max(0.0, min(1.0, c))

        if _q2_part_matches_hint_set(part, suspicious_norm):
            c *= Q2_CONF_HINT_SUSPICIOUS_FACTOR
        if _q2_part_matches_hint_set(part, weak_parts_norm):
            c *= Q2_CONF_HINT_WEAK_DESC_FACTOR

        row["confidence"] = round(max(0.0, min(1.0, c)), 3)


def _matching_fallback_on_ai_error(
    candidates: list[dict[str, str]],
    *,
    error: str,
    row_reason: str,
    raw_preview: str | None = None,
) -> dict[str, Any]:
    """Единый формат при сбое ProxyAPI / невалидном JSON — downstream всегда получает rows + summary."""
    out: dict[str, Any] = {
        "error": error,
        "rows": [
            {
                "part": c["part"],
                "damage_type": c["damage_type"],
                "decision": "undetermined",
                "reason": row_reason,
                "confidence": 0.0,
                "evidence_sources": [],
            }
            for c in candidates
        ],
        "summary": {
            "related_count": 0,
            "not_related_count": 0,
            "undetermined_count": len(candidates),
        },
    }
    if raw_preview is not None:
        out["raw_preview"] = raw_preview
    return out


def analyze_question_2_damage_matching(
    case_id: int,
    accident_context: dict[str, Any],
    question_1_gpt: dict[str, Any] | None,
    question_1_analysis: dict[str, Any] | None,
    vision_analysis: dict[str, Any] | None,
    damage_validation: dict[str, Any] | None,
    damage_table: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Классификация повреждений по отношению к обстоятельствам ДТП. Результат → result_json['question_2_analysis'].
    """
    candidates = _collect_damage_candidates(
        question_1_gpt,
        question_1_analysis,
        damage_table,
    )

    if not candidates:
        logger.info("[case_id=%s] Question 2 matching: нет кандидатов повреждений", case_id)
        return {
            "rows": [],
            "summary": {"related_count": 0, "not_related_count": 0, "undetermined_count": 0},
        }

    if accident_context.get("error"):
        logger.warning("[case_id=%s] Question 2 matching: accident_context с ошибкой", case_id)
        return {
            "error": "accident_context unavailable",
            "rows": [
                {
                    "part": c["part"],
                    "damage_type": c["damage_type"],
                    "decision": "undetermined",
                    "reason": "Контекст ДТП не извлечён",
                    "confidence": 0.0,
                    "evidence_sources": [],
                }
                for c in candidates
            ],
            "summary": {
                "related_count": 0,
                "not_related_count": 0,
                "undetermined_count": len(candidates),
            },
        }

    if not (settings.PROXYAPI_API_KEY or "").strip():
        logger.warning("[case_id=%s] Question 2 matching: пропуск — нет API ключа", case_id)
        return {
            "skipped": True,
            "reason": "PROXYAPI_API_KEY not configured",
            "rows": [
                {
                    "part": c["part"],
                    "damage_type": c["damage_type"],
                    "decision": "undetermined",
                    "reason": "GPT недоступен",
                    "confidence": 0.0,
                    "evidence_sources": [],
                }
                for c in candidates
            ],
            "summary": {
                "related_count": 0,
                "not_related_count": 0,
                "undetermined_count": len(candidates),
            },
        }

    vision = vision_analysis or {}
    photo_damages: list[Any] = []
    if not vision.get("error") and not vision.get("skipped"):
        photo_damages = vision.get("photo_damages") or []

    user_prompt, prompt_truncated, match_pm, match_dm = _q2_user_prompt_under_cap(
        case_id,
        accident_context,
        candidates,
        damage_validation,
        photo_damages,
        int(settings.PROXYAPI_MAX_Q2_PROMPT_CHARS),
    )

    logger.info(
        "[case_id=%s] Question 2 matching: кандидатов %s, размер prompt %s симв.%s",
        case_id,
        len(candidates),
        len(user_prompt),
        " (ужато под лимит)" if prompt_truncated else "",
    )
    if prompt_truncated:
        logger.info(
            "[case_id=%s] Question 2 matching: prompt урезан под PROXYAPI_MAX_Q2_PROMPT_CHARS=%s",
            case_id,
            settings.PROXYAPI_MAX_Q2_PROMPT_CHARS,
        )

    try:
        api = send_anonymized_chat(
            case_id,
            SYSTEM_PROMPT_Q2_MATCHING,
            user_prompt,
            model=settings.PROXYAPI_MODEL,
            temperature=float(settings.PROXYAPI_TEMPERATURE_PRIMARY),
        )
    except (ProxyAPIError, PiiLeakError, PrivacyConfigError) as e:
        logger.error("[case_id=%s] Ошибка Question 2 matching: %s", case_id, e)
        return _matching_fallback_on_ai_error(
            candidates,
            error=str(e),
            row_reason="Ошибка вызова GPT",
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
        logger.error("[case_id=%s] Question 2 matching: невалидный JSON", case_id)
        return _matching_fallback_on_ai_error(
            candidates,
            error="Invalid JSON from GPT",
            row_reason="Невалидный JSON от GPT",
            raw_preview=content[:400].replace("\n", " "),
        )

    result = _normalize_matching_result(
        parsed,
        candidates,
        match_part_max=match_pm,
        match_damage_type_max=match_dm,
    )
    _adjust_q2_confidence_for_validation_hints(result["rows"], damage_validation)
    logger.info(
        "[case_id=%s] Question 2 matching: related=%s, not_related=%s, undetermined=%s",
        case_id,
        result["summary"]["related_count"],
        result["summary"]["not_related_count"],
        result["summary"]["undetermined_count"],
    )
    return result
