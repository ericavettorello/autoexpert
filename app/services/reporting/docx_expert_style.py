"""
Жёсткая стилизация текста для DOCX: экспертный акт, без «GPT-воды».
Удаление запрещённых слов, номинальные формулировки, эвристики давности и связи с ДТП.
"""

from __future__ import annotations

import re
from typing import Any

# Подстроки, недопустимые в пользовательском тексте DOCX (нижний регистр для проверки).
DOCX_BANNED_LEXEMES: tuple[str, ...] = (
    "видно",
    "наблюдается",
    "наблюдаются",
    "указано",
    "указана",
    "указаны",
    "имеется",
    "имеются",
    "зафиксировано",
    "зафиксированы",
    "можно увидеть",
    "предположительно видно",
    "возможно видно",
    "можно предположить",
    "скорее всего",
)

# Паттерны: удаляем целиком или заменяем на пустое / точку.
_BANNED_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?iu)\bвидно\b[,:\s]*", re.IGNORECASE), ""),
    (re.compile(r"(?iu)\bна\s+фото\s+видно\b[,:\s]*", re.IGNORECASE), ""),
    (re.compile(r"(?iu)\bвизуально\s+наблюдается\b[,:\s]*", re.IGNORECASE), ""),
    (re.compile(r"(?iu)\bнаблюдается\b[,:\s]*", re.IGNORECASE), ""),
    (re.compile(r"(?iu)\bнаблюдаются\b[,:\s]*", re.IGNORECASE), ""),
    (re.compile(r"(?iu)\bимеется\b[,:\s]*", re.IGNORECASE), ""),
    (re.compile(r"(?iu)\bимеются\b[,:\s]*", re.IGNORECASE), ""),
    (re.compile(r"(?iu)\bзафиксировано\b[,:\s]*", re.IGNORECASE), ""),
    (re.compile(r"(?iu)\bзафиксированы\b[,:\s]*", re.IGNORECASE), ""),
    (re.compile(r"(?iu)\bуказано\b[,:\s]*", re.IGNORECASE), ""),
    (re.compile(r"(?iu)\bуказаны\b[,:\s]*", re.IGNORECASE), ""),
    (re.compile(r"(?iu)\bуказана\b[,:\s]*", re.IGNORECASE), ""),
    (re.compile(r"(?iu)\bможно\s+увидеть\b[,:\s]*", re.IGNORECASE), ""),
    (re.compile(r"(?iu)\bпредположительно\s+видно\b[,:\s]*", re.IGNORECASE), ""),
    (re.compile(r"(?iu)\bвозможно\s+видно\b[,:\s]*", re.IGNORECASE), ""),
    (re.compile(r"(?iu)\bможно\s+предположить\b[,:\s]*", re.IGNORECASE), ""),
    (re.compile(r"(?iu)\bскорее\s+всего\b[,:\s]*", re.IGNORECASE), ""),
)

_POVREZH_POVREZH = re.compile(
    r"(?iu)повреждение\s*,\s*повреждён\s+|повреждение\s*:\s*повреждение\s+",
)

_RE_STALE = re.compile(
    r"коррози|ржавчин|загрязнен|потускн|износ|стары|вымыван|сглажен",
    re.IGNORECASE,
)
_RE_FRESH = re.compile(
    r"чистые\s+края|без\s+коррози|отсутстви[ея]\s+коррози|яркие\s+контрасты|свеж",
    re.IGNORECASE,
)


def _clean_spaces(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


def strip_expert_banned_phrases(text: str) -> str:
    """Удаляет запрещённые вводные и лишние слова; чистит пробелы."""
    t = _clean_spaces(text)
    for rx, repl in _BANNED_PATTERNS:
        t = rx.sub(repl, t)
    t = re.sub(r"\s*,\s*,+", ", ", t)
    t = re.sub(r"\s*:\s*:\s*", ": ", t)
    t = _POVREZH_POVREZH.sub("Повреждение ", t)
    t = re.sub(r"(?iu)\bповреждение\s+повреждени[ея]\b", "повреждение", t)
    t = re.sub(r"(?iu)\bповреждение\s*:\s*повреждение\b", "повреждение", t)
    return _clean_spaces(t)


def docx_text_contains_banned_style(text: str) -> list[str]:
    """Возвращает список найденных запрещённых лексем (нижний регистр)."""
    low = (text or "").lower()
    found: list[str] = []
    for w in DOCX_BANNED_LEXEMES:
        if w in low:
            found.append(w)
    return found


def relation_label_tri_state(rel: bool | None) -> str:
    """Текстовая метка связи с ДТП (только допустимые значения)."""
    if rel is True:
        return "связано"
    if rel is False:
        return "не связано"
    return "неопределённо"


def infer_damage_recency(comment: str, damage_type: str) -> tuple[str, str]:
    """
    Давность: свежее | старое | неопределённое + краткое основание.
    Только эвристика по тексту finding; без выдуманных признаков.
    """
    blob = f"{comment} {damage_type}".strip()
    if not blob:
        return "неопределённое", "недостаточно данных в описании"
    if _RE_STALE.search(blob):
        return "старое", "признаки длительного существования по описанию (коррозия, загрязнение, износ)"
    if _RE_FRESH.search(blob):
        return "свежее", "по описанию без признаков длительного существования"
    return "неопределённое", "по представленному описанию признаки давности не установлены"


def build_dtp_relation_basis(
    finding: dict[str, Any],
    accident_context: dict[str, Any] | None,
    relation_label: str,
) -> str:
    """Краткое основание для связи с ДТП (правила + данные finding)."""
    com = str(finding.get("comment") or "")
    part = str(finding.get("part") or "")
    ac = accident_context if isinstance(accident_context, dict) else {}

    if relation_label == "неопределённо":
        return "недостаточно данных для однозначной привязки к обстоятельствам ДТП"

    if relation_label == "не связано":
        bits: list[str] = []
        if _RE_STALE.search(com):
            bits.append("признаки длительного существования")
        iz = str(ac.get("impact_zone") or "").lower()
        vs = str(finding.get("vehicle_side") or "").lower()
        if iz and vs and vs not in ("неопределено", "") and vs not in iz:
            bits.append("зона повреждения не согласуется с описанием зоны удара")
        if bits:
            return "; ".join(bits)
        return "по сочетанию признаков связь с описанными обстоятельствами ДТП не установлена"

    # связано
    iz2 = str(ac.get("impact_zone") or "").lower()
    if iz2 and part and any(
        x in part.lower() for x in ("перед", "бампер", "капот", "крыл")
    ):
        if any(z in iz2 for z in ("перед", "лев", "прав")):
            return "соответствует зоне и характеру воздействия по материалам дела"
    return "соответствует зоне повреждений по материалам дела"


def build_recency_basis_override(
    comment: str,
    damage_type: str,
    recency: str,
) -> str:
    """Уточнение основания давности (согласовано с infer_damage_recency)."""
    _, base = infer_damage_recency(comment, damage_type)
    if recency == "неопределённое":
        return base
    return base


def sanitize_insufficient_photo_summary(text: str) -> str:
    """Сводка при нехватке фото: без запрещённых слов, коротко."""
    t = strip_expert_banned_phrases(text)
    if len(t) > 320:
        t = t[:317].rstrip() + "…"
    return t

