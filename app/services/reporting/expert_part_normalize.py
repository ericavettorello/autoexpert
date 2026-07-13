"""
Нормализация наименований деталей для экспертного заключения: единая номенклатура, без дублей-синонимов.
"""

from __future__ import annotations

import re


def _clean_spaces(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


# Порядок важен: сначала варианты с «левый/правый блок фары».
_PART_SYNONYM_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\bлевый\s+блок\s+фары\b"), "левая фара"),
    (re.compile(r"(?i)\bправый\s+блок\s+фары\b"), "правая фара"),
    (re.compile(r"(?i)\bблок\s+фары\b"), "фара"),
    (re.compile(r"(?i)\bугол[а]?\s+(?:переднего|заднего)\s+бампера\b"), "бампер"),
    (re.compile(r"(?i)\bугол\s+бампера\b"), "бампер"),
    (re.compile(r"(?i)\bчасть\s+крыла\b"), "крыло"),
    (re.compile(r"(?i)\bчасть\s+крыл[аая]\b"), "крыло"),
)


def normalize_expert_part_display(part: str) -> str:
    """
    Синонимы → канон: фара, бампер, крыло (сторона и уточнения по возможности сохраняются).
    """
    s = _clean_spaces(part)
    if not s:
        return s
    out = s
    for rx, repl in _PART_SYNONYM_PATTERNS:
        out = rx.sub(repl, out)
    return _clean_spaces(out)
