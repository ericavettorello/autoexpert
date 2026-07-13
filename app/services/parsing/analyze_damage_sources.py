"""
Анализ повреждений по damage_sources (Question 1): нормализация, дедупликация.

Использует уже извлечённые строки damage_table (extract_damages_from_texts).
"""

from __future__ import annotations

import re
from typing import Any

from app.core.logger import get_logger
from app.services.parsing.extract_damages import extract_damages_from_texts

logger = get_logger(__name__)

# Служебные слова в описаниях (убираем при нормализации)
FILLER_PHRASES = [
    "имеется",
    "имеется ",
    "наблюдается",
    "наблюдается ",
    "выявлено",
    "выявлены",
    "имеют место",
    "в ходе осмотра",
    "при осмотре",
]

# Типы повреждений (длинные фразы раньше для приоритета)
DAMAGE_TYPE_KEYWORDS: list[tuple[str, str]] = [
    ("вытяжение", "вытяжение"),
    ("деформация", "деформация"),
    ("вмятина", "вмятина"),
    ("царапина", "царапина"),
    ("потертость", "потертость"),
    ("скол", "скол"),
    ("трещина", "трещина"),
    ("разрыв", "разрыв"),
    ("коррозия", "коррозия"),
    ("лкп", "повреждение лкп"),
    ("окраска", "повреждение окраски"),
    ("повреждение", "повреждение"),
    ("дефект", "дефект"),
]

# Сокращения в наименованиях деталей → развёрнутая форма для единообразия
PART_ABBREV_REPLACEMENTS: list[tuple[str, str]] = [
    (r"\bпередн\.\s*", "передняя "),
    (r"\bзадн\.\s*", "задняя "),
    (r"\bлев\.\s*", "левая "),
    (r"\bправ\.\s*", "правая "),
    (r"\bнаружн\.\s*", "наружная "),
    (r"\bвнутр\.\s*", "внутренняя "),
    (r"\bверхн\.\s*", "верхняя "),
    (r"\bнижн\.\s*", "нижняя "),
]


def _expand_part_abbreviations(text: str) -> str:
    s = text.lower().strip()
    for pattern, repl in PART_ABBREV_REPLACEMENTS:
        s = re.sub(pattern, repl, s, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", s).strip()


def _strip_fillers(text: str) -> str:
    s = text.lower()
    for phrase in FILLER_PHRASES:
        s = s.replace(phrase, " ")
    return re.sub(r"\s+", " ", s).strip()


def _infer_damage_type(description: str) -> str:
    desc = _strip_fillers(description)
    if not desc or desc == "-":
        return "не указано"
    for needle, canonical in DAMAGE_TYPE_KEYWORDS:
        if needle in desc:
            return canonical
    return "прочее"


def _canonical_part_key(part_display: str) -> str:
    """Ключ для группировки: одинаковый набор значимых токенов → один ключ."""
    s = _expand_part_abbreviations(part_display)
    tokens = [t for t in re.split(r"[^\wа-яё]+", s, flags=re.IGNORECASE) if len(t) > 1]
    if not tokens:
        return ""
    return " ".join(sorted(set(tokens)))


# Ядро детали (самое длинное совпадение) + позиционные уточнения для слияния «бампер» / «передний правый бампер».
_KNOWN_CORE_PARTS: frozenset[str] = frozenset(
    {
        "противотуманка",
        "подкрылок",
        "лонжерон",
        "амортизатор",
        "брызговик",
        "спойлер",
        "облицовка",
        "накладка",
        "молдинг",
        "решетка",
        "противотуман",
        "стойка",
        "петля",
        "ручка",
        "зеркало",
        "панель",
        "рама",
        "арка",
        "крыша",
        "порог",
        "стекло",
        "фонарь",
        "фара",
        "дверь",
        "капот",
        "крыло",
        "бампер",
    }
)

_POSITION_QUALIFIERS: frozenset[str] = frozenset(
    {
        "передний",
        "передняя",
        "переднее",
        "задний",
        "задняя",
        "заднее",
        "левый",
        "левая",
        "левое",
        "правый",
        "правая",
        "правое",
        "верхний",
        "верхняя",
        "верхнее",
        "нижний",
        "нижняя",
        "нижнее",
        "наружный",
        "наружная",
        "наружное",
        "внутренний",
        "внутренняя",
        "внутреннее",
        "средний",
        "средняя",
        "среднее",
    }
)


def _part_tokens(part_display: str) -> list[str]:
    s = _expand_part_abbreviations(part_display)
    return [t for t in re.split(r"[^\wа-яё]+", s, flags=re.IGNORECASE) if len(t) > 1]


def _core_noun_from_tokens(tokens: list[str]) -> str | None:
    tl = [x.lower() for x in tokens]
    best = None
    bl = 0
    for t in tl:
        if t in _KNOWN_CORE_PARTS and len(t) > bl:
            best = t
            bl = len(t)
    return best


def _parse_core_and_qualifiers(part_display: str) -> tuple[str | None, frozenset[str]]:
    tokens = _part_tokens(part_display)
    if not tokens:
        return None, frozenset()
    tl = [x.lower() for x in tokens]
    core = _core_noun_from_tokens(tl)
    if not core:
        return None, frozenset(tl)
    quals = frozenset(x for x in tl if x in _POSITION_QUALIFIERS)
    return core, quals


def consolidate_part_labels(part_labels: list[str]) -> dict[str, str]:
    """
    Сопоставляет общее и уточнённое имя одной детали: «бампер» и «передний правый бампер» → одно
    уточнённое. Если для ядра несколько несовместимых уточнений (левый и правый бампер) и есть ещё
    общее «бампер» — общее не сливаем. При одном уточнении и общем без уточнения — сливаем в уточнённое.
    """
    unique = list(dict.fromkeys(p.strip() for p in part_labels if p and str(p).strip()))
    if len(unique) <= 1:
        return {u: u for u in unique}

    parsed: list[tuple[str, str | None, frozenset[str]]] = []
    for u in unique:
        core, quals = _parse_core_and_qualifiers(u)
        parsed.append((u, core, quals))

    by_core: dict[str, list[tuple[str, str | None, frozenset[str]]]] = {}
    for u, core, quals in parsed:
        ck = core if core else "__unparsed__"
        by_core.setdefault(ck, []).append((u, core, quals))

    out: dict[str, str] = {}
    for core, group in by_core.items():
        if core == "__unparsed__":
            for u, _, _ in group:
                out[u] = u
            continue
        specifics = [x for x in group if len(x[2]) > 0]
        generics = [x for x in group if len(x[2]) == 0]
        if len(specifics) == 1 and generics:
            rep = specifics[0][0]
            out[rep] = rep
            for g in generics:
                out[g[0]] = rep
        else:
            for x in group:
                out[x[0]] = x[0]
    return out


_HEADLIGHT_SATELLITE_RX = re.compile(
    r"(?i)(?:"
    r"фар[ыуеаио]?\b|"
    r"корпус\w*\s+фар|"
    r"креплен\w*\s+фар|"
    r"панел\w*\s+фар|"
    r"пластик\w*\s+фар|"
    r"элемент\w*\s+фар|"
    r"кромк\w*\s+фар|"
    r"рядом\s+с\s+фар|"
    r"зон\w*\s+фар|"
    r"обод\w*\s+фар"
    r")"
)


def _is_headlight_anchor_label(p: str) -> bool:
    s = p.strip()
    if not s:
        return False
    if re.match(r"(?i)^фара$", s):
        return True
    return bool(
        re.search(
            r"(?i)(?:^|[\s,;])(передняя|задняя|правая|левая)\s+фара(?:[\s,;]|$)",
            s,
        )
    )


def _is_headlight_zone_satellite(p: str) -> bool:
    s = p.strip()
    if not s or _is_headlight_anchor_label(s):
        return False
    return bool(_HEADLIGHT_SATELLITE_RX.search(s))


def _satellite_side_conflict(sat: str, target_canonical: str) -> bool:
    tc = target_canonical.lower()
    sl = sat.lower()
    if tc.startswith("правая"):
        if "лев" in sl and "прав" not in sl:
            return True
    if tc.startswith("левая"):
        if "прав" in sl and "лев" not in sl:
            return True
    return False


def build_headlight_assembly_map(part_labels: list[str]) -> dict[str, str]:
    """
    Подписи вокруг одной фары (панель в зоне крепления, кромка корпуса, «рядом с фарой»)
    сливаются с якорной строкой «правая/левая/передняя/задняя фара» или «фара», если якорь один.
    """
    unique = list(dict.fromkeys(p.strip() for p in part_labels if p and str(p).strip()))
    if len(unique) <= 1:
        return {u: u for u in unique}

    out: dict[str, str] = {u: u for u in unique}
    satellites = [u for u in unique if _is_headlight_zone_satellite(u)]
    if not satellites:
        return out

    def _has_word(pat: str, u: str) -> bool:
        return bool(re.search(pat, u, flags=re.I))

    ar = [u for u in unique if _has_word(r"(?:^|[\s,;])правая\s+фара(?:[\s,;]|$)", u)]
    al = [u for u in unique if _has_word(r"(?:^|[\s,;])левая\s+фара(?:[\s,;]|$)", u)]
    af = [u for u in unique if _has_word(r"(?:^|[\s,;])передняя\s+фара(?:[\s,;]|$)", u)]
    ab = [u for u in unique if _has_word(r"(?:^|[\s,;])задняя\s+фара(?:[\s,;]|$)", u)]
    ap = [u for u in unique if re.match(r"(?i)^фара$", u.strip())]

    def _merge_satellites_to(target: str) -> None:
        for u in satellites:
            if _satellite_side_conflict(u, target):
                continue
            out[u] = target

    if ar and not al:
        _merge_satellites_to("правая фара")
        return out
    if al and not ar:
        _merge_satellites_to("левая фара")
        return out
    if af and not ab:
        _merge_satellites_to("передняя фара")
        return out
    if ab and not af:
        _merge_satellites_to("задняя фара")
        return out
    if ap and not (ar or al or af or ab):
        _merge_satellites_to("фара")
        return out

    if ar and al:
        for u in satellites:
            sl = u.lower()
            if "лев" in sl and "прав" not in sl:
                out[u] = "левая фара"
            elif "прав" in sl and "лев" not in sl:
                out[u] = "правая фара"
        return out

    if not (ar or al or af or ab or ap):
        if len(satellites) < 2:
            return out
        has_l = any("лев" in s.lower() and "прав" not in s.lower() for s in satellites)
        has_r = any("прав" in s.lower() and "лев" not in s.lower() for s in satellites)
        if has_l and has_r:
            return out
        for u in satellites:
            out[u] = "фара"

    return out


def collapse_merge_similar_rows_by_part_key(
    rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    После consolidate_part_labels одна физическая деталь может остаться в нескольких строках
    с разными описаниями — объединяем в одну запись (описания и источники склеиваем).
    """
    if not rows:
        return []
    buckets: dict[str, dict[str, Any]] = {}
    order: list[str] = []

    for d in rows:
        part = str(d.get("part") or "").strip()
        pk = _canonical_part_key(part) or part.lower()
        if pk not in buckets:
            buckets[pk] = {
                "part": part,
                "damage_type": str(d.get("damage_type") or "прочее"),
                "sources": [],
                "descriptions": [],
            }
            order.append(pk)
        b = buckets[pk]
        if len(part) > len(b["part"]):
            b["part"] = part
        dt = str(d.get("damage_type") or "").strip()
        if dt:
            if b.get("damage_type") in ("", "прочее"):
                b["damage_type"] = dt
            elif dt not in b["damage_type"]:
                b["damage_type"] = f"{b['damage_type']}; {dt}"
        for s in d.get("sources") or []:
            if s not in b["sources"]:
                b["sources"].append(s)
        for descr in d.get("descriptions") or []:
            ds = str(descr).strip()
            if ds and ds != "-" and ds not in b["descriptions"]:
                b["descriptions"].append(ds)

    out: list[dict[str, Any]] = []
    for pk in order:
        b = buckets[pk]
        out.append(
            {
                "part": b["part"],
                "damage_type": b["damage_type"],
                "sources": b["sources"],
                "descriptions": b["descriptions"],
            }
        )
    return out


def collapse_gpt_normalized_damages(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Ответ question_1_gpt: после unify названий сливаем строки с одной part_key
    (модель иногда дублирует «бампер» и «передний правый бампер»).
    """
    if not items:
        return []
    parts: list[str] = []
    for x in items:
        if isinstance(x, dict) and str(x.get("part") or "").strip():
            parts.append(str(x.get("part")).strip())
    uni = consolidate_part_labels(parts)
    merged_after = list(dict.fromkeys(uni.get(p, p) for p in parts if p))
    hl = build_headlight_assembly_map(merged_after)
    tmp: list[dict[str, Any]] = []
    for x in items:
        if not isinstance(x, dict):
            continue
        p = str(x.get("part") or "").strip()
        xx = dict(x)
        p1 = uni.get(p, p)
        xx["part"] = hl.get(p1, p1)
        tmp.append(xx)

    buckets: dict[str, list[dict[str, Any]]] = {}
    order: list[str] = []
    for x in tmp:
        pk = _canonical_part_key(str(x.get("part") or ""))
        if pk not in buckets:
            buckets[pk] = []
            order.append(pk)
        buckets[pk].append(x)

    out: list[dict[str, Any]] = []
    for pk in order:
        group = buckets[pk]
        if len(group) == 1:
            out.append(group[0])
            continue
        best_part = max((str(g.get("part") or "") for g in group), key=len)
        descs: list[str] = []
        dts: list[str] = []
        for g in group:
            de = re.sub(r"\s+", " ", str(g.get("description") or "").replace("\xa0", " ")).strip()
            if de and de not in descs:
                descs.append(de)
            dt = re.sub(r"\s+", " ", str(g.get("damage_type") or "").replace("\xa0", " ")).strip()
            if dt and dt not in dts:
                dts.append(dt)
        out.append(
            {
                "part": best_part,
                "damage_type": "; ".join(dts) if dts else "",
                "description": "; ".join(descs) if descs else "",
            }
        )
    return out


def _humanize_part(part_display: str) -> str:
    """Читаемая форма детали после раскрытия сокращений."""
    s = _expand_part_abbreviations(part_display)
    return s.strip() or part_display.strip()


def normalize_damage_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """
    Приводит сырую строку из damage_table к нормализованному виду.

    Вход (типичные поля): part_name, damage_description, source_filename, document_id (опционально).
    """
    part_raw = (entry.get("part_name") or "").strip()
    desc_raw = (entry.get("damage_description") or "").strip()
    if desc_raw == "-":
        desc_raw = ""

    part_display = _humanize_part(part_raw)
    part_key = _canonical_part_key(part_raw) or _canonical_part_key(part_display)
    damage_type = _infer_damage_type(desc_raw)

    description_clean = _strip_fillers(desc_raw) if desc_raw else ""

    return {
        "part": part_display,
        "part_key": part_key,
        "damage_type": damage_type,
        "source_filename": entry.get("source_filename") or "",
        "document_id": entry.get("document_id"),
        "description_raw": description_clean or desc_raw or "-",
        "original_damage_description": desc_raw,
    }


def _description_merge_key(original_desc: str) -> str:
    """
    Ключ слияния: только одна и та же деталь и то же исходное описание (после схлопывания пробелов).
    Разные формулировки / разные повреждения одной детали не объединяем.
    """
    x = re.sub(r"\s+", " ", (original_desc or "").strip().lower())
    if not x or x == "-":
        return "__nodesc__"
    return x[:500]


def merge_similar_damages(
    damages: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Объединяет только полные дубликаты: одна деталь (part_key) и то же текст описания.
    Источники внутри bucket: приоритет document_id, иначе имена файлов.

    Возвращает (список для экспорта/анализа, трассировка схлопнутых строк).
    """
    buckets: dict[tuple[str, str], dict[str, Any]] = {}
    key_order: list[tuple[str, str]] = []
    drops: list[dict[str, Any]] = []

    for d in damages:
        pk = d.get("part_key") or ""
        orig = (d.get("original_damage_description") or "").strip()
        if not orig:
            orig = (d.get("description_raw") or "").strip()
        dk = _description_merge_key(orig)
        key = (pk, dk)

        if key not in buckets:
            buckets[key] = {
                "part": d.get("part") or "",
                "damage_type": d.get("damage_type") or "прочее",
                "_doc_ids": set(),
                "_filenames": [],
                "descriptions": [],
                "_output_row_no": len(key_order) + 1,
            }
            key_order.append(key)
        else:
            b0 = buckets[key]
            drops.append(
                {
                    "source_filename": d.get("source_filename") or "",
                    "original_part_name": d.get("part") or "",
                    "original_damage_description": orig,
                    "drop_reason": "merged_into_other",
                    "merged_into_row_no": b0["_output_row_no"],
                    "stage": "question_1_merge",
                }
            )

        b = buckets[key]
        if d.get("part") and len(d["part"]) > len(b["part"]):
            b["part"] = d["part"]

        doc_id = d.get("document_id")
        if doc_id is not None:
            b["_doc_ids"].add(int(doc_id))

        fn = d.get("source_filename") or ""
        if fn and fn not in b["_filenames"]:
            b["_filenames"].append(fn)

        descr = (d.get("description_raw") or "").strip()
        if descr and descr != "-" and descr not in b["descriptions"]:
            b["descriptions"].append(descr)

    out: list[dict[str, Any]] = []
    for key in key_order:
        b = buckets[key]
        doc_ids_sorted = sorted(b["_doc_ids"])
        sources: list[Any] = doc_ids_sorted if doc_ids_sorted else b["_filenames"]
        item = {
            "part": b["part"],
            "damage_type": b["damage_type"],
            "sources": sources,
            "descriptions": b["descriptions"],
        }
        out.append(item)

    return out, drops


def analyze_damage_sources(context: dict[str, Any]) -> dict[str, Any]:
    """
    Строит question_1_analysis из context.

    Берёт damage_sources и text_results; извлекает повреждения через extract_damages_from_texts
    (если в context ещё нет damages_result), иначе использует уже готовый damages_result.
    """
    case_id = context["case_id"]
    text_results: list[dict[str, Any]] = context.get("text_results") or []
    result_json = context.get("result_json") or {}
    routing = result_json.get("analysis_routing") or {}
    damage_sources = routing.get("damage_sources") or []

    filename_to_doc_id: dict[str, int] = {}
    for r in text_results:
        fn = r.get("filename")
        did = r.get("document_id")
        if fn and did is not None:
            filename_to_doc_id[str(fn)] = int(did)

    damage_ids = {
        (d.get("document_id") if isinstance(d, dict) else d) for d in damage_sources
    }
    damage_ids = {d for d in damage_ids if d is not None}

    damages_result = context.get("damages_result")
    if damages_result is None:
        if damage_ids:
            text_items = [
                {
                    "document_id": r.get("document_id"),
                    "filename": r.get("filename"),
                    "text": r.get("text") or "",
                    "doc_type": r.get("doc_type"),
                }
                for r in text_results
                if r.get("document_id") in damage_ids
            ]
            text_items = [
                i for i in text_items if i.get("document_id") is not None and i.get("filename")
            ]
        else:
            text_items = [
                {
                    "document_id": r["document_id"],
                    "filename": r["filename"],
                    "text": r.get("text") or "",
                    "doc_type": r.get("doc_type"),
                }
                for r in text_results
            ]
        damages_result = extract_damages_from_texts(text_items)
        context["damages_result"] = damages_result
        context["result_json"]["damage_table"] = damages_result

    rows = damages_result.get("rows") or []

    normalized: list[dict[str, Any]] = []
    for row in rows:
        fn = row.get("source_filename") or ""
        doc_id = row.get("document_id")
        if doc_id is None and fn:
            doc_id = filename_to_doc_id.get(fn)
        entry = {
            "part_name": row.get("part_name", ""),
            "damage_description": row.get("damage_description", ""),
            "source_filename": fn,
            "document_id": doc_id,
        }
        normalized.append(normalize_damage_entry(entry))

    _labels = [str(n.get("part") or "").strip() for n in normalized if n.get("part")]
    _uni = consolidate_part_labels(_labels)
    for n in normalized:
        p = str(n.get("part") or "").strip()
        if p and p in _uni:
            n["part"] = _uni[p]
        n["part_key"] = _canonical_part_key(str(n.get("part") or ""))

    merged, merge_drop_trace = merge_similar_damages(normalized)
    merged = collapse_merge_similar_rows_by_part_key(merged)

    question_1 = {
        "normalized_damages": merged,
        "summary": {
            "total_unique_damages": len(merged),
            "raw_row_count_before_merge": len(normalized),
            "merge_drop_count": len(merge_drop_trace),
        },
        "merge_drop_trace": merge_drop_trace,
    }

    logger.info(
        f"[case_id={case_id}] Анализ повреждений завершён: {len(merged)} уникальных деталей "
        f"(после объединения общих/уточнённых названий и слияния описаний; "
        f"схлопнуто точных дублей: {len(merge_drop_trace)})"
    )

    return question_1

