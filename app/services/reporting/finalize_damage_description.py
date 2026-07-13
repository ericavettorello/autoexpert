"""
Финальная нормализация текста описания повреждения непосредственно перед записью в DOCX.
Не меняет пайплайн извлечения — только постобработка строки для ячейки таблицы.
"""

from __future__ import annotations

import re

from app.services.reporting.damage_export_normalize import strip_servicing_words_damage_description
from app.services.reporting.docx_expert_style import strip_expert_banned_phrases
from app.services.reporting.expert_format_damage_cell import (
    expert_format_damage_cell_safe,
    primary_part_genitive_phrase,
)

# --- константы длины: допускается полный перечень повреждений по детали (без усечения «до N пунктов») ---
_FINALIZE_SOFT_MAX = 2200
_FINALIZE_HARD_MAX = 2800
_MAX_SEMANTIC_ELEMENTS = 48

# Замены: длинные фразы раньше коротких (pattern, replacement), regex IGNORECASE
_FINALIZE_SUBSTITUTIONS: tuple[tuple[str, str], ...] = (
    (r"нарушение\s+лакокрасочного\s+покрытия", "нарушение ЛКП"),
    (r"лакокрасочного\s+покрытия", "ЛКП"),
    (r"частично\s+разрушение\b", "частичное разрушение"),
    (r"деформация\s+и\s+нарушение\s+ЛКП", "деформация, нарушение ЛКП"),
    (r"деформация\s+и\s+нарушение\s+лкп", "деформация, нарушение ЛКП"),
)

_FINALIZE_JUNK_RES: tuple[re.Pattern[str], ...] = (
    re.compile(r"илл\.\s*[\d–\-—]+\s*(?:и|,)?\s*[\d–\-—]*", re.IGNORECASE),
    re.compile(r"рис\.\s*[\d–\-—]+", re.IGNORECASE),
    re.compile(r"таблица\s*№?\s*\d+", re.IGNORECASE),
    re.compile(r"\bвысота\s+\d+\s*(?:мм|см|м)?\b", re.IGNORECASE),
    re.compile(r"\b\d+\s*(?:мм|см)\s*(?:высот[аы])?\b", re.IGNORECASE),
)


def _clean_spaces(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


def _apply_substitutions(t: str) -> str:
    for pat, repl in _FINALIZE_SUBSTITUTIONS:
        t = re.sub(pat, repl, t, flags=re.IGNORECASE)
    return t


def _fix_slom_razrushenie(t: str) -> str:
    # Сначала вариант «слом / разрушение слом», иначе второй паттерн съест только «слом/разрушение» и оставит лишнее «слом».
    t = re.sub(r"(?i)слом\s*/\s*разрушение\s+слом\b", "слом, разрушение", t)
    t = re.sub(r"(?i)слом\s*/\s*разрушение\b(?!\s+слом\b)", "слом, разрушение", t)
    return t


def _reorder_genitive_then_damage_type(s: str) -> str:
    """
    «…облицовки и навесных элементов деформация» → «деформация облицовки и навесных элементов»
    (именительный тип повреждения должен вести фразу, не хвостом).
    """
    if not (s or "").strip():
        return s
    t = s
    pairs = (
        (
            r"(?i)(облицовки\s+и\s+навесных\s+элементов)\s+"
            r"(деформация|вмятина|сколы?|трещины?|потертости?|нарушение(?:\s+лкп)?)\b",
            lambda m: f"{m.group(2)} {m.group(1)}",
        ),
        (
            r"(?i)(навесных\s+элементов\s+и\s+облицовки)\s+"
            r"(деформация|вмятина|сколы?|трещины?|потертости?|нарушение(?:\s+лкп)?)\b",
            lambda m: f"{m.group(2)} {m.group(1)}",
        ),
    )
    for pat, repl in pairs:
        t = re.sub(pat, repl, t)
    return t


# Локализация «часть внешней панели» без указания детали — дополняем родителем из названия строки.
_VAGUE_PANEL_LOCAL = re.compile(
    r"(?i)\b((?:передн|задн)[а-яё]*\s+(?:лев|прав)[а-яё]*\s+част[иь]\s+внешн[а-яё]*\s+панели)\b"
)


def _inject_part_after_vague_panel_phrase(text: str, part_name: str | None) -> str:
    if not part_name or not (text or "").strip():
        return text
    gen = primary_part_genitive_phrase(str(part_name).strip())
    if not gen:
        return text
    low_full = text.lower()
    if gen.lower() in low_full:
        return text
    m = _VAGUE_PANEL_LOCAL.search(text)
    if not m:
        return text
    pos = m.end(1)
    after = text[pos:].lstrip()
    if re.match(
        r"(?i)(?:бампера|бампер|крыла|крыло|капота|капот|двери|дверь|фары|фара|"
        r"порога|порог|стекла|стекло|накладки|накладка|решетки|решетка)\b",
        after,
    ):
        return text
    return text[:pos].rstrip() + " " + gen + text[pos:]


def _fix_deformacija_lkp_prefix(t: str) -> str:
    """
    «деформация и/и нарушение … деформация с изгибом …» → основная деформация + «, нарушение ЛКП».
    """
    ts = t.strip()
    for pat in (
        r"^деформация\s+и\s+нарушение\s+ЛКП\s+(деформация\s+.+)$",
        r"^деформация\s*,\s*нарушение\s+ЛКП\s+(деформация\s+.+)$",
    ):
        m = re.search(rf"(?is){pat}", ts)
        if m:
            return _clean_spaces(f"{m.group(1)}, нарушение ЛКП")
    return t


def _merge_duplicate_razrushenie_clauses(parts: list[str]) -> list[str]:
    """«слом, разрушение» + «разрушение крепежной…» → одна фраза."""
    if len(parts) < 2:
        return parts
    out: list[str] = []
    i = 0
    while i < len(parts):
        a = parts[i].strip()
        if i + 1 < len(parts):
            b = parts[i + 1].strip()
            aw = a.rstrip(".,;").split()
            bw = b.split()
            if aw and bw and aw[-1].lower().rstrip(",") == bw[0].lower().rstrip(","):
                prefix = " ".join(aw[:-1]).rstrip(",").strip()
                merged = f"{prefix}, {b}".strip() if prefix else b
                out.append(_clean_spaces(merged))
                i += 2
                continue
        out.append(a)
        i += 1
    return out


def _strip_filler_words_and_phrases(t: str) -> str:
    """Убираем «воду»: объёмность, локализации, вводные конструкции."""
    x = t
    patterns = (
        r"(?i)\bобъемн(ая|ое|ой|ые)?\s+",
        r"(?i)\bв\s+(средней|правой|левой|задней|передней|нижней|верхней)\s+части\s*",
        r"(?i)\bпо\s+всей\s+площади\s*",
        r"(?i)\bтакже\s+имеются\s*",
        r"(?i)\bвыявлено\s*,?\s*",
        r"(?i)\bимеются\s+следы\s+",
        r"(?i)\bустановлено\s*,?\s*",
        r"(?i)\bотмечаются?\s+",
    )
    for pat in patterns:
        x = re.sub(pat, " ", x)
    return _clean_spaces(x)


def _norm_segment_key(s: str) -> str:
    """Ключ для схлопывания близких по смыслу сегментов."""
    x = s.lower().strip()
    x = re.sub(r"объемн(ая|ой|ое|ые)?\s+", "", x)
    x = re.sub(r"\bв\s+(средней|задней|передней|правой|левой)\s+части\s*", "", x)
    x = re.sub(r"\s+", " ", x).strip()
    return x


def _dedupe_semantic_segments(parts: list[str]) -> list[str]:
    """Убирает дубли по смыслу (в т.ч. «деформация с изгибом» vs «объемная деформация с изгибом…»)."""
    kept: list[str] = []
    keys: list[str] = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        nk = _norm_segment_key(p)
        if len(nk) < 4:
            continue
        drop = False
        for i, ek in enumerate(keys):
            if nk == ek:
                drop = True
                break
            if len(nk) >= 12 and len(ek) >= 12:
                if "деформация" in nk and "деформация" in ek:
                    if nk in ek or ek in nk:
                        if len(nk) <= len(ek):
                            drop = True
                            break
                        kept.pop(i)
                        keys.pop(i)
                        break
                elif "потертост" in nk and "потертост" in ek:
                    if nk in ek or ek in nk:
                        if len(nk) <= len(ek):
                            drop = True
                            break
                        kept.pop(i)
                        keys.pop(i)
                        break
                elif "нарушение лкп" in nk and "нарушение лкп" in ek:
                    drop = True
                    break
        if drop:
            continue
        kept.append(p)
        keys.append(nk)
    return kept


def _drop_redundant_subclauses(parts: list[str]) -> list[str]:
    """«… нарушение ЛКП; нарушение ЛКП» — вторая часть лишняя."""
    if len(parts) < 2:
        return parts
    acc: list[str] = []
    joined_lower = ""
    for p in parts:
        pl = p.strip().lower()
        if pl in ("нарушение лкп", "лкп") and "нарушение лкп" in joined_lower:
            continue
        if len(pl) >= 8 and pl in joined_lower:
            continue
        acc.append(p.strip())
        joined_lower = (joined_lower + " " + pl).strip()
    return acc


def _fuse_deformacija_zalom_potertosti(parts: list[str]) -> list[str]:
    """
    Сжимает «деформация с изгибом» + «деформация с заломом и потертостями»
    → «деформация с изгибом, залом, потертости» (если оба про деформацию).
    """
    if len(parts) < 2:
        return parts
    base_idx = None
    zalom_idx = None
    for i, p in enumerate(parts):
        pl = p.lower()
        if re.match(r"^деформация\s+с\s+изгибом", pl):
            base_idx = i
        if "залом" in pl and "потертост" in pl and pl.startswith("деформация"):
            zalom_idx = i
    if base_idx is None or zalom_idx is None or base_idx == zalom_idx:
        return parts
    base = parts[base_idx]
    z = parts[zalom_idx]
    extras: list[str] = []
    if re.search(r"залом", z, re.I):
        extras.append("залом")
    if re.search(r"потертост", z, re.I):
        extras.append("потертости")
    fused = base.rstrip(".,;") + ", " + ", ".join(extras)
    new_parts = [p for j, p in enumerate(parts) if j not in (base_idx, zalom_idx)]
    new_parts.insert(min(base_idx, zalom_idx), _clean_spaces(fused))
    return new_parts


def _flatten_comma_phrases(parts: list[str]) -> list[str]:
    """Делит элементы по запятым — отдельные смысловые кирпичи."""
    flat: list[str] = []
    for p in parts:
        for sub in re.split(r"\s*,\s*", p.strip()):
            s = _clean_spaces(sub)
            if s:
                flat.append(s)
    return flat


def _drop_redundant_meaning_tokens(parts: list[str]) -> list[str]:
    """
    «деформация» + «деформация с изгибом» → оставить развёрнутую форму.
    «разрушение» + «частичное разрушение» → оставить частичное.
    Двойные «потертости» → один раз.
    """
    joined = " ".join(parts).lower()
    has_chast = "частичное разрушение" in joined
    has_deform_phrase = bool(re.search(r"деформация\s+с\s", joined)) or any(
        "деформация" in p.lower() and len(p.split()) > 1 for p in parts
    )
    seen_potert = False
    out: list[str] = []
    for p in parts:
        pl = p.strip().lower().rstrip(".,;")
        if pl == "деформация" and has_deform_phrase:
            continue
        if pl in ("разрушение", "разрушения") and has_chast:
            continue
        if re.fullmatch(r"разрушение", pl) and "частичное разрушение" in joined:
            continue
        if "потертост" in pl:
            if seen_potert:
                continue
            seen_potert = True
        out.append(p.strip())
    return out


def _output_sort_key(p: str) -> tuple[int, int, str]:
    """
    Порядок строки в отчёте: деформация → слом / частичное или полное разрушение
    → залом/изгиб/смещение (без деформации в той же фразе) → потертости → ЛКП → прочее.
    Внутри группы разрушения: сначала «слом», затем «частичное разрушение», затем «разрушение».
    """
    pl = p.lower()
    if "деформация" in pl:
        return (1, 0, pl)
    if "слом" in pl:
        return (2, 0, pl)
    if "частичное разрушение" in pl:
        return (2, 1, pl)
    if "разрушение" in pl:
        return (2, 2, pl)
    if "изгиб" in pl or "залом" in pl or "смещен" in pl:
        return (3, 0, pl)
    if "потертост" in pl or "наслоен" in pl:
        return (4, 0, pl)
    if "лкп" in pl or "нарушение" in pl:
        return (5, 0, pl)
    return (9, 0, pl)


def _dedupe_similar_after_sort(parts: list[str]) -> list[str]:
    """Убирает почти совпадающие короткие хвосты после упорядочивания."""
    if len(parts) < 2:
        return parts
    out: list[str] = []
    for p in parts:
        pl = p.lower()
        skip = False
        for o in out:
            ol = o.lower()
            if pl != ol and len(pl) >= 6 and (pl in ol or ol in pl):
                if len(pl) < len(ol):
                    skip = True
                    break
        if not skip:
            out.append(p)
    return out


def _limit_semantic_elements(parts: list[str], max_n: int = _MAX_SEMANTIC_ELEMENTS) -> list[str]:
    if not parts:
        return parts
    sorted_p = sorted(parts, key=_output_sort_key)
    return sorted_p[:max_n]


def _unify_vocabulary_tokens(t: str) -> str:
    """Короткие канонические формулировки внутри строки."""
    x = t
    x = re.sub(r"(?i)имеются\s+", "", x)
    x = re.sub(r"(?i)\bследы\s+некачественного\s+ремонта\b", "следы некачественного ремонта", x)
    return _clean_spaces(x)


def _trim_hanging_end(t: str) -> str:
    t = t.strip()
    t = re.sub(r"[\s,;]+$", "", t)
    while True:
        t2 = re.sub(r"\s+(и|а|но|с|со|в|во|на|по|для|при|к|ко)\s*$", "", t, flags=re.IGNORECASE)
        if t2 == t:
            break
        t = t2.strip()
    return t.rstrip(" ,;—-")


def _truncate_by_segments(t: str, hard: int) -> str:
    if len(t) <= hard:
        return t
    segments: list[str] = []
    for chunk in re.split(r"(?<=[;,])\s+|(?<=\s)/\s+", t):
        c = chunk.strip().strip(";,")
        if c:
            segments.append(c)
    if not segments:
        chunk = t[:hard]
        return chunk.rsplit(" ", 1)[0] if " " in chunk else chunk
    acc: list[str] = []
    total = 0
    for seg in segments:
        sep = ", " if acc else ""
        if total + len(sep) + len(seg) > hard:
            break
        acc.append(seg)
        total += len(sep) + len(seg)
    if not acc:
        # Первый сегмент сам по себе длиннее hard (или split не режет строку).
        # Нельзя вызывать рекурсию с тем же t — будет RecursionError (дело с длинным описанием в DOCX).
        head = t.split(";", 1)[0].strip()
        if not head or head == t.strip():
            chunk = t[:hard]
            return chunk.rsplit(" ", 1)[0] if " " in chunk else chunk
        return _truncate_by_segments(head, hard)
    return ", ".join(acc)


def finalize_damage_description(text: str, part_name: str | None = None) -> str:
    """
    Последняя стадия перед записью в ячейку DOCX: синонимы, схлопывание смысловых дублей,
    обрезка мусора и хвостов, ограничение длины, экспертный формат тип+деталь.
    """
    if text is None or str(text).strip() in ("", "-", "—"):
        return "-" if not text or str(text).strip() in ("-", "—") else _clean_spaces(str(text))

    t = _clean_spaces(str(text))
    if not t:
        return "-"

    scrubbed = strip_servicing_words_damage_description(t)
    if scrubbed.strip():
        t = scrubbed

    t = _apply_substitutions(t)
    t = _fix_slom_razrushenie(t)
    t = _fix_deformacija_lkp_prefix(t)
    t = _reorder_genitive_then_damage_type(t)

    for rx in _FINALIZE_JUNK_RES:
        t = rx.sub(" ", t)
    t = _clean_spaces(t)
    t = _strip_filler_words_and_phrases(t)
    t = _unify_vocabulary_tokens(t)

    t = re.sub(r"\s+/\s*", "; ", t)
    raw_parts = [
        _reorder_genitive_then_damage_type(p.strip()) for p in t.split(";") if p.strip()
    ]
    raw_parts = _merge_duplicate_razrushenie_clauses(raw_parts)
    raw_parts = _dedupe_semantic_segments(raw_parts)
    raw_parts = _fuse_deformacija_zalom_potertosti(raw_parts)
    raw_parts = _drop_redundant_subclauses(raw_parts)

    # точные дубли после нормализации
    seen_l: set[str] = set()
    uniq_parts: list[str] = []
    for p in raw_parts:
        k = p.lower()
        if k in seen_l:
            continue
        seen_l.add(k)
        uniq_parts.append(p)

    merged = ", ".join(uniq_parts) if uniq_parts else t
    t = re.sub(r"\s*,\s*,+", ", ", merged)
    t = _clean_spaces(t.replace(";,", ";").replace(",;", ";"))

    # Финальная структура: много пунктов по одной детали (тип: описание (степень)), без искусственного «только первые N»
    flat_parts = _flatten_comma_phrases(uniq_parts if uniq_parts else ([t] if t else []))
    flat_parts = [_clean_spaces(_strip_filler_words_and_phrases(x)) for x in flat_parts]
    flat_parts = [x for x in flat_parts if x]
    if len(flat_parts) == 1 and "," in flat_parts[0]:
        flat_parts = _flatten_comma_phrases(flat_parts)

    flat_parts = _drop_redundant_meaning_tokens(flat_parts)
    flat_parts.sort(key=_output_sort_key)
    flat_parts = _dedupe_similar_after_sort(flat_parts)
    flat_parts = _limit_semantic_elements(flat_parts, _MAX_SEMANTIC_ELEMENTS)

    t = ", ".join(flat_parts) if flat_parts else merged
    t = _clean_spaces(re.sub(r"\s*,\s*,+", ", ", t))
    t = _trim_hanging_end(t)

    if len(t) > _FINALIZE_SOFT_MAX:
        t = _truncate_by_segments(t, _FINALIZE_HARD_MAX)
        t = _trim_hanging_end(t)

    if not t:
        return "-"

    t = _inject_part_after_vague_panel_phrase(t, part_name)
    t = expert_format_damage_cell_safe(t, part_name)
    if not t or str(t).strip() in ("", "-", "—"):
        return "-"
    t = strip_expert_banned_phrases(t)
    if not t or str(t).strip() in ("", "-", "—"):
        return "-"
    return t
