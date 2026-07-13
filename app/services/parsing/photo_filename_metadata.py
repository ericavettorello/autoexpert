"""
Метаданные из имени файла изображения (дополнительный сигнал для text ↔ photo matching).

Не используется как единственное основание для выводов; только усиливает совпадение с текстом повреждения.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.services.parsing.extract_damages import VALID_PART_KEYWORDS

# (каноническая деталь RU, tuple синонимов в нижнем регистре для поиска в нормализованной строке)
# Синонимы упорядочены — сначала длинные варианты (матчим по вхождению подстроки).
_FILENAME_PART_ALIASES: list[tuple[str, tuple[str, ...]]] = [
    ("подкрылок", ("подкрылок", "подкрыл", "inner_fender", "wheel_liner", "fender_liner")),
    ("бампер", ("бампер", "bumper", "bamper")),
    ("крыло", ("крыло", "крыл", "fender", "wing", "krylo", "wings")),
    ("капот", ("капот", "hood", "kapot", "motorhaube")),
    ("дверь", ("дверь", "door", "dver")),
    ("фара", ("фара", "headlight", "headlamp", "fara")),
    ("фонарь", ("фонарь", "taillight", "tail_light", "rearlight", "rear_light")),
    ("стекло", ("стекло", "glass", "windshield", "лобовое")),
    ("зеркало", ("зеркало", "mirror")),
    ("порог", ("порог", "sill", "rocker")),
    ("арк", ("арка", "arch")),
    ("крыша", ("крыша", "roof")),
    ("багажник", ("багажник", "trunk", "boot")),
    ("накладка", ("накладка", "cover", "trim")),
    ("радиатор", ("радиатор", "radiator")),
    ("решетка", ("решетка", "grille", "grill")),
    ("диск", ("диск", "wheel", "rim")),
]

# Дополняем из VALID_PART_KEYWORDS одиночными русскими токенами (если ещё нет в списке)
_CANONICAL_PART_SET = {x[0] for x in _FILENAME_PART_ALIASES}
for _kw in VALID_PART_KEYWORDS:
    _lk = _kw.strip().lower()
    if not _lk or _lk in _CANONICAL_PART_SET:
        continue
    # короткие общие суффиксы уже покрыты составными alias
    if len(_lk) < 3:
        continue
    _FILENAME_PART_ALIASES.append((_lk, (_lk,)))
    _CANONICAL_PART_SET.add(_lk)

_FILENAME_PART_ALIASES.sort(key=lambda t: max(len(a) for a in t[1]), reverse=True)

_WEAK_GENERIC_RE = re.compile(
    r"^(img|jpeg|jpg|dsc|dscf|dcsf|dcim|mvimg|pic|photo|screenshot|snapshot|scan|"
    r"collage|whatsapp|tel|vid|mvi|gopr|drone)[_\s]?\d",
    re.IGNORECASE,
)

# Только цифры и разделители после усечения префикса
_NUMERIC_ONLY_RE = re.compile(r"^[\d\s\-_\.()\[\]]+$")


def _basename_only(filename: str) -> str:
    raw = (filename or "").strip().replace("\\", "/")
    if not raw:
        return ""
    return Path(raw).name


def parse_photo_filename_metadata(filename: str) -> dict[str, Any]:
    """
    Извлекает из имени файла (или member пути архива) часть, сторону и зону.

    Возвращает:
      - detected_part: краткое русскоязычное имя детали или None
      - side: левая|правая|передняя|задняя или None (совместимо с полем vehicle_side в vision)
      - zone: front|rear или None
      - use_for_matching: False для «мусорных» имён (IMG_1234, DSC0001, ...)
    """
    base = _basename_only(filename)
    if not base:
        return {
            "detected_part": None,
            "side": None,
            "zone": None,
            "use_for_matching": False,
        }

    stem = base
    if "." in stem:
        stem = stem.rsplit(".", 1)[0]

    norm = stem.lower()
    norm = re.sub(r"[_\-.]+", " ", norm)
    norm = re.sub(r"\s+", " ", norm).strip()

    out_part: str | None = None
    out_side: str | None = None
    out_zone: str | None = None

    if not norm:
        return {
            "detected_part": None,
            "side": None,
            "zone": None,
            "use_for_matching": False,
        }

    if _WEAK_GENERIC_RE.match(norm) or _NUMERIC_ONLY_RE.match(norm):
        return {
            "detected_part": None,
            "side": None,
            "zone": None,
            "use_for_matching": False,
        }

    # --- деталь: самый длинный совпавший алиас
    for canonical, aliases in _FILENAME_PART_ALIASES:
        for al in aliases:
            if len(al) >= 2 and al in norm:
                out_part = canonical
                break
        if out_part:
            break

    tokens = norm.split()

    def _token_side_zone(tok: str) -> tuple[str | None, str | None]:
        tl = tok.lower().strip()
        if re.search(r"передн", tl) or tl in ("front", "fwd"):
            return "передняя", "front"
        if re.search(r"задн", tl) or tl in ("rear", "back"):
            return "задняя", "rear"
        if tl.startswith("l_") or tl.startswith("l-") or tl in ("left", "lh", "lhs"):
            return "левая", None
        if tl.startswith("r_") or tl.startswith("r-") or tl in ("right", "rh", "rhs"):
            return "правая", None
        if "лев" in tl and len(tl) <= 14:
            return "левая", None
        if "прав" in tl and len(tl) <= 14:
            return "правая", None
        if tl in ("перед", "переди", "f") or tl.startswith("fr_"):
            return None, "front"
        if tl in ("зад", "rr") or tl.startswith("rr_"):
            return None, "rear"
        return None, None

    side_hits: list[str] = []
    zone_hits: list[str] = []
    for t in tokens:
        s1, z1 = _token_side_zone(t)
        if s1:
            side_hits.append(s1)
        if z1:
            zone_hits.append(z1)

    # целая строка: «левое», «правая» как одно слово
    if re.search(r"(?<![а-яё])лев(ой|ая|ое|ый|ую)(?![а-яё])", norm) or " left " in f" {norm} ":
        side_hits.append("левая")
    if re.search(r"(?<![а-яё])прав(ой|ая|ое|ый|ую)(?![а-яё])", norm) or " right " in f" {norm} ":
        side_hits.append("правая")

    if side_hits:
        # при противоречии не выставляем сторону (консервативно)
        if len(set(side_hits)) == 1:
            out_side = side_hits[0]

    if zone_hits:
        if len(set(zone_hits)) == 1:
            out_zone = zone_hits[0]

    if out_zone is None:
        if re.search(r"\bпередн|\bперед\b|капот|лобов", norm) and not re.search(r"\bзадн", norm):
            out_zone = "front"
        elif re.search(r"\bзадн|\bзад\b|багажник|trunk|boot", norm) and not re.search(r"\bпередн", norm):
            out_zone = "rear"

    # «только транслит без кириллицы» — если ничего не нашли, не считать сигналом
    has_alpha = any(c.isalpha() for c in norm)
    has_cyr = bool(re.search(r"[а-яё]", norm))
    has_latin = bool(re.search(r"[a-z]", norm))

    structured = bool(out_part or out_side or out_zone)
    if not structured:
        if has_alpha and (has_cyr or (has_latin and len(norm) >= 6)):
            # есть буквы, но ни одной известной детали/стороны — не включаем matching (антигаллюцинация)
            pass
        return {
            "detected_part": None,
            "side": None,
            "zone": None,
            "use_for_matching": False,
        }

    # противоречие стороны в одном имени
    if side_hits and len(set(side_hits)) > 1:
        return {
            "detected_part": out_part,
            "side": None,
            "zone": out_zone,
            "use_for_matching": bool(out_part or out_zone),
        }

    use = bool(out_part or out_side or out_zone)
    return {
        "detected_part": out_part,
        "side": out_side,
        "zone": out_zone,
        "use_for_matching": use,
    }
