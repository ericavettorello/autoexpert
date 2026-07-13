"""
Экспертный формат колонки «Описание повреждений» перед DOCX: [тип повреждения] + [деталь].
Конкретный тип из текста сохраняется; шаблон «повреждение [деталь]» — только если типа нет.
Несколько однотипных «повреждение …» в одной фразе сворачиваются в «повреждение: …, …» (consolidate_repeated_generic_damage).
Дубли «повреждение» + «повреждён/на/…» и разметка «деталь — тип» — normalize_damage_phrase.
"""

from __future__ import annotations

import re
from typing import Any

# Пересказы акта / вводные (удаляются; тип повреждения из текста не выдумываем).
_BANNED_DOCUMENT_PHRASES: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?iu)\bв\s+описании\s+также\s+указаны\s*,?\s*"),
    # Не отрезать «… указано, что …» коротким паттерном — см. отдельно «указано, что» ниже.
    re.compile(r"(?iu)\bв\s+описании\s+указаны\s*,?\s*"),
    re.compile(r"(?iu)\bв\s+описании\s+также\s+указано\s*,?\s*"),
    re.compile(r"(?iu)\bтакже\s+указаны\s*,?\s*"),
    re.compile(r"(?iu)(?<!\bне\s)\bуказаны\s+"),
    re.compile(r"(?iu)\bимеются\s+детали\s*,?\s*"),
    re.compile(r"(?iu)\bмелкие\s+детали\s*,?\s*"),
    # «в описании указано, что …»
    re.compile(r"(?iu)\bв\s+описании\s+указано\s*,?\s*что\s+"),
    re.compile(r"(?iu)\bуказано\s*,?\s*что\s+"),
    # «… имеет повреждения» / «имеются повреждения»
    re.compile(r"(?iu)\bимеет\s+повреждени[яе]\b\s*"),
    re.compile(r"(?iu)\bимеются\s+повреждени[яе]\b\s*"),
    re.compile(r"(?iu)\bследует\s+отметить\s*,?\s*что\s+"),
)

# Конкретный тип повреждения в тексте — при наличии НЕ подменяем на «повреждение [деталь]».
# Не считаем типом размытое «повреждение/повреждения» без уточнения (это не замена вмятине/деформации).
_CONCRETE_DAMAGE_TYPE = re.compile(
    r"(?iu)(?:"
    r"\bвмятин[аы]?\b|"
    r"\bдеформаци[ияя]\b|"
    r"\bскол[аы]?\b|"
    r"\bтрещин[аы]?\b|"
    r"\bпотертост[ьи]\b|"
    r"\bразрыв[аы]?\b|"
    r"\bцарапин[аы]?\b|"
    r"\bкоррози[ияя]\b|"
    r"\bнарушени[ея]\s+лкп\b|"
    r"\bнарушение\s+лкп\b|"
    r"(?<![а-яё])\bлкп\b|"
    r"\bразрушени[ея]\b|"
    r"\bотрыв\b|"
    r"\bдефект[аы]?\b"
    r")",
)

# Именительный → родительный (только для fallback «повреждение …»).
_NOM_TO_GEN: dict[str, str] = {
    "капот": "капота",
    "бампер": "бампера",
    "крыло": "крыла",
    "дверь": "двери",
    "фара": "фары",
    "фонарь": "фонаря",
    "стекло": "стекла",
    "порог": "порога",
    "арка": "арки",
    "крыша": "крыши",
    "молдинг": "молдинга",
    "накладка": "накладки",
    "решетка": "решетки",
    "рама": "рамы",
    "панель": "панели",
    "зеркало": "зеркала",
    "ручка": "ручки",
    "петля": "петли",
    "амортизатор": "амортизатора",
    "противотуманка": "противотуманки",
    "подкрылок": "подкрылка",
    "лонжерон": "лонжерона",
    "стойка": "стойки",
}


def _clean_spaces(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


# Повтор «повреждение …» в одной фразе (без конкретных типов вмятина/скол/…).
_GENERIC_DAMAGE_ITEM = re.compile(r"^(?iu)повреждение\s+(.+)$")


def consolidate_repeated_generic_damage(text: str) -> str:
    """
    Несколько фрагментов «повреждение <деталь>» через запятую → «повреждение: д1, д2, …».
    Не трогает смеси с вмятиной/сколами/… и уже оформленное «повреждение: …».
    Убирает дубль «повреждение повреждение», нормализует запятые и пробелы.
    """
    if not (text or "").strip():
        return text or ""
    t = _clean_spaces(text)
    t = re.sub(r"(?iu)\bповреждение\s+повреждение\b", "повреждение", t)
    clauses = [c.strip() for c in re.split(r"\s*;\s*", t) if c.strip()]
    if not clauses:
        return t
    merged = "; ".join(_consolidate_one_comma_clause_generic_damage(c) for c in clauses)
    merged = re.sub(r"\s*,\s*,+", ", ", merged)
    return _clean_spaces(merged)


def _consolidate_one_comma_clause_generic_damage(clause: str) -> str:
    c = _clean_spaces(clause)
    if not c:
        return c
    parts = [p.strip() for p in re.split(r"\s*,\s*", c) if p.strip()]
    if len(parts) < 2:
        return c
    details: list[str] = []
    for p in parts:
        m = _GENERIC_DAMAGE_ITEM.match(p)
        if not m:
            return c
        details.append(_clean_spaces(m.group(1)))
    return "повреждение: " + ", ".join(details)


# Краткие и полные формы причастия / прилагательного (избыточны при «повреждение» в той же строке).
# Включая написание без буквы «ё».
_DAMAGE_PARTICIPLE_LEXEMES: tuple[str, ...] = (
    "повреждён",
    "поврежден",
    "повреждена",
    "повреждены",
    "повреждено",
    "повреждённый",
    "повреждённая",
    "повреждённое",
    "повреждённые",
    "поврежденный",
    "поврежденная",
    "поврежденное",
    "поврежденные",
)
_DAMAGE_PARTICIPLE = re.compile(
    r"(?iu)\b(?:" + "|".join(re.escape(x) for x in _DAMAGE_PARTICIPLE_LEXEMES) + r")\b"
)


def normalize_damage_phrase(text: str) -> str:
    """
    Пост-обработка: убирает дубли «повреждение» + «повреждён/на/ны» и приводит перечисления к одному формату.
    При «повреждение» и перечислении через запятую: «повреждение: [деталь] — [конкретный тип]» или «повреждение: …».
    """
    if not (text or "").strip():
        return text or ""
    if ";" in text:
        chunks = [normalize_damage_phrase(c.strip()) for c in text.split(";") if c.strip()]
        return "; ".join(chunks)
    return _normalize_damage_phrase_single(_clean_spaces(text))


def _normalize_damage_phrase_single(t: str) -> str:
    if re.search(r"(?iu)\bповреждение\b", t):
        t = _strip_damage_participles_near_generic(t)
    t = _clean_spaces(re.sub(r"\s*,\s*,+", ", ", t))
    t = _restructure_damage_nomination_phrase(t)
    return _clean_spaces(t)


def _strip_damage_participles_near_generic(text: str) -> str:
    """Если в строке есть «повреждение», убираем формы «повреждён/на/ны/…» (двойная номинация)."""
    t = _DAMAGE_PARTICIPLE.sub(" ", text)
    t = re.sub(r"(?iu)\bповреждение\s+повреждение\b", "повреждение", t)
    t = re.sub(r"\s*,\s*,+", ", ", t)
    t = re.sub(r"(?iu)\s*:\s*,", ": ", t)
    t = re.sub(r"(?iu),\s*:", ":", t)
    return _clean_spaces(t)


def _restructure_damage_nomination_phrase(t: str) -> str:
    mcol = re.match(r"(?is)^повреждение\s*:\s*(.+)$", t)
    if mcol and "—" not in mcol.group(1):
        tail = mcol.group(1).strip()
        segs = [_clean_spaces(x) for x in tail.split(",") if _clean_spaces(x)]
        if len(segs) == 2:
            a, b = segs
            if not has_concrete_damage_type(a) and has_concrete_damage_type(b):
                return f"повреждение: {a} — {b}"
        return t

    parts = [_clean_spaces(p) for p in t.split(",") if _clean_spaces(p)]
    if len(parts) < 2:
        return t

    low_eq = [re.sub(r"\s+", " ", p).lower() for p in parts]
    if any(p == "повреждение" for p in low_eq):
        rest = [p for i, p in enumerate(parts) if low_eq[i] != "повреждение"]
        concretes = [p for p in rest if has_concrete_damage_type(p)]
        details = [p for p in rest if not has_concrete_damage_type(p)]
        if not rest:
            return "повреждение"
        if details and concretes:
            return f"повреждение: {', '.join(details)} — {', '.join(concretes)}"
        if details:
            return f"повреждение: {', '.join(details)}"
        return f"повреждение: {', '.join(concretes)}"

    if len(parts) == 2:
        a, b = parts
        if re.match(r"(?is)^повреждение\s+.+$", a) and has_concrete_damage_type(b):
            inner = re.match(r"(?is)^повреждение\s+(.+)$", a)
            if inner:
                det = inner.group(1).strip()
                if det and not has_concrete_damage_type(det):
                    return f"повреждение: {det} — {b}"

    return t


def _finalize_expert_cell(s: str) -> str:
    t = consolidate_repeated_generic_damage(_clean_spaces(s))
    return normalize_damage_phrase(t)


def _strip_document_meta_phrases(text: str) -> str:
    t = text
    for rx in _BANNED_DOCUMENT_PHRASES:
        t = rx.sub(" ", t)
    t = re.sub(r"\s+,", ",", t)
    t = re.sub(r",\s*,+", ", ", t)
    return _clean_spaces(t)


def _strip_vague_damage_noun_phrases(text: str) -> str:
    """Убираем размытые «повреждения» в сочетаниях вроде «капот имеет повреждения» (оставляем сущность детали)."""
    t = text
    t = re.sub(
        r"(?iu)\bчто\s+([а-яё\-]+)\s+имеет\s+повреждени[яе]\b",
        r"\1",
        t,
    )
    t = re.sub(
        r"(?iu)([а-яё\-]+)\s+имеет\s+повреждени[яе]\b",
        r"\1",
        t,
    )
    t = re.sub(r"(?iu)\bповреждени[яе]\s+капота\b", "капота", t)
    t = re.sub(r"(?iu)^что\s+", "", t)
    return _clean_spaces(t)


def _normalize_elements_krepleniya(text: str) -> str:
    return re.sub(r"(?iu)\bэлементы\s+крепления\s+", "креплений ", text)


def has_concrete_damage_type(s: str) -> bool:
    """True, если в тексте есть конкретный тип (вмятина, деформация, сколы, …), а не только слово «повреждение»."""
    if not (s or "").strip():
        return False
    return bool(_CONCRETE_DAMAGE_TYPE.search(s))


def primary_part_genitive_phrase(part_name: str) -> str | None:
    """
    Первая известная деталь в названии строки (ном. падеж) → родительный для привязки локализации
    («часть внешней панели бампера»).
    """
    if not (part_name or "").strip():
        return None
    for w in re.split(r"[\s/\-]+", part_name.strip()):
        low = w.lower().strip(".,;:")
        if len(low) < 2:
            continue
        g = _NOM_TO_GEN.get(low)
        if g:
            return g
    return None


def _single_token_part_genitive(token: str) -> str | None:
    low = token.lower().strip(".,;:!?—-–")
    return _NOM_TO_GEN.get(low)


def _format_generic_damage_of_detail(detail_phrase: str) -> str:
    """
    Крайний случай: в тексте нет конкретного типа повреждения — «повреждение» + деталь.
    Не вызывать, если has_concrete_damage_type True.
    """
    d = _clean_spaces(detail_phrase)
    if not d:
        return detail_phrase
    d = _normalize_elements_krepleniya(d)
    low = d.lower().strip()
    words = low.split()
    if len(words) == 1:
        g = _single_token_part_genitive(words[0])
        if g:
            return f"повреждение {g}"
        return f"повреждение {low}"
    if len(words) == 2:
        w1, w2 = words[0], words[1]
        g2 = _single_token_part_genitive(w2)
        if g2 and w1 in (
            "передний",
            "задний",
            "правый",
            "левый",
            "передняя",
            "задняя",
            "правая",
            "левая",
            "верхний",
            "нижний",
            "верхняя",
            "нижняя",
        ):
            return f"повреждение {w1} {g2}"
        g1 = _single_token_part_genitive(w1)
        if g1 and w2 in _NOM_TO_GEN:
            return f"повреждение {g1} {_NOM_TO_GEN[w2]}"
    return f"повреждение {low}"


def _prepare_segment_text(seg: str) -> str:
    s = _clean_spaces(seg)
    s = _strip_document_meta_phrases(s)
    s = _strip_vague_damage_noun_phrases(s)
    s = _normalize_elements_krepleniya(s)
    s = _strip_document_meta_phrases(s)
    s = _clean_spaces(s)
    return s


def _format_one_segment(seg: str, part_name: str | None) -> str:
    s = _prepare_segment_text(seg)
    if not s or s in ("-", "—"):
        if part_name and str(part_name).strip():
            return _format_generic_damage_of_detail(str(part_name).strip())
        return _clean_spaces(seg)

    if has_concrete_damage_type(s):
        return s

    return _format_generic_damage_of_detail(s)


def expert_format_damage_cell(text: str, part_name: str | None = None) -> str:
    """
    Приоритет: сохранить формулировку с конкретным типом повреждения из исходного текста.
    Fallback «повреждение [деталь]» — только если такого типа в строке нет.
    """
    if text is None:
        return ""
    raw = _clean_spaces(str(text))
    if not raw or raw in ("-", "—"):
        if part_name and str(part_name).strip() not in ("", "—", "-"):
            return _finalize_expert_cell(_format_generic_damage_of_detail(str(part_name).strip()))
        return raw if raw else "-"

    t = _prepare_segment_text(raw)
    if not t:
        if part_name and str(part_name).strip():
            return _finalize_expert_cell(_format_generic_damage_of_detail(str(part_name).strip()))
        return raw

    if ";" in t:
        parts = [p.strip() for p in t.split(";") if p.strip()]
        if len(parts) > 1:
            return _finalize_expert_cell("; ".join(_format_one_segment(p, part_name) for p in parts))

    if "," in t and not has_concrete_damage_type(t):
        parts = [p.strip() for p in t.split(",") if p.strip()]
        if len(parts) > 1:
            return _finalize_expert_cell(", ".join(_format_one_segment(p, part_name) for p in parts))

    return _finalize_expert_cell(_format_one_segment(t, part_name))


def expert_format_damage_cell_safe(text: Any, part_name: Any = None) -> str:
    p = str(part_name).strip() if part_name is not None else None
    if p in ("", "—", "-", "None"):
        p = None
    return expert_format_damage_cell(str(text or ""), p)
