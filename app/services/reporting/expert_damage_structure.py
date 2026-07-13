"""
Структура описания повреждений для экспертного заключения:
«тип повреждения: описание (лёгкое|среднее|сильное)»; объединение всех повреждений детали без обрезки по числу пунктов.
"""

from __future__ import annotations

import re

from app.services.reporting.finalize_damage_description import finalize_damage_description

# Степень по методике: лёгкое / среднее / сильное (допускаются «легкое», ё/е)
_SEVERITY_MARK = re.compile(
    r"(?i)(?:\(|\b)(лёгкое|легкое|среднее|сильное)(?:\)|\b)"
)
# Альтернативные признаки степени (если уже есть в тексте — не дописываем)
_LEGACY_DEGREE = re.compile(
    r"(?i)(незначительн|умеренн|выраженн|слаб\w*|глубок\w*|сильн\w*\s+степен|"
    r"лёгкая|легкая|средняя|сильная)"
)

_SPLIT_CLAUSES = re.compile(r"[\n;]+")

def _clean_spaces(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


def clause_has_severity_mark(clause: str) -> bool:
    """В фрагменте указана степень (триада или близкие формулировки)."""
    c = (clause or "").strip()
    if not c or len(c) < 4:
        return True
    if _SEVERITY_MARK.search(c):
        return True
    if _LEGACY_DEGREE.search(c):
        return True
    return False


def apply_severity_to_clauses(text: str, default_severity: str = "среднее") -> str:
    """
    Разбивает по «;» и переводам строки; к каждому осмысленному фрагменту без степени
    добавляет « (лёгкое|среднее|сильное)» по умолчанию.
    """
    raw = _clean_spaces(str(text or ""))
    if not raw or raw in ("-", "—"):
        return raw
    # единичный разделитель — сохраняем «;» между пунктами
    parts = [p.strip() for p in _SPLIT_CLAUSES.split(raw) if p.strip()]
    if len(parts) <= 1 and ";" in raw and "\n" not in raw:
        parts = [p.strip() for p in raw.split(";") if p.strip()]
    out: list[str] = []
    for p in parts:
        if len(p) < 6:
            out.append(p)
            continue
        if clause_has_severity_mark(p):
            out.append(p)
        else:
            p2 = p.rstrip(" ,.;")
            out.append(f"{p2} ({default_severity})")
    return "; ".join(out)


def collapse_excessive_damage_repetition(text: str) -> str:
    """Убирает избыточное повторение «деформация, деформация, …»."""
    t = text
    changed = True
    while changed:
        changed = False
        t2 = re.sub(r"(?iu)(деформация)\s*[,;]\s*\1\b", r"\1", t)
        if t2 != t:
            t = t2
            changed = True
    return _clean_spaces(t)


def apply_expert_damage_structure(
    desc: str,
    part_name: str | None,
    *,
    default_severity: str = "среднее",
) -> str:
    """Пайплайн: степени по фрагментам → схлопывание повторов → finalize (без усечения по числу пунктов)."""
    d = collapse_excessive_damage_repetition(_clean_spaces(str(desc or "")))
    if not d or d in ("-", "—"):
        return finalize_damage_description(d, part_name)
    d = apply_severity_to_clauses(d, default_severity=default_severity)
    return finalize_damage_description(d, part_name)
