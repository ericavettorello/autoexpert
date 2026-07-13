"""
Извлечение повреждений в табличном формате экспертного заключения.

Формат результата:
{
    "rows": [
        {
            "row_no": 1,
            "part_name": "Крыло передн. лев.",
            "damage_description": "вытяжение, деформация, ...",
            "expert_comment": "-",
            "source_filename": "example.pdf"
        }
    ],
    "summary": {"count": 1, "extraction_mode": "table|fallback_text|narrative_text|none"},
    "warnings": []
}
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from app.core.logger import get_logger

logger = get_logger(__name__)

# Обрезка длинных строк в логах (DEBUG), чтобы не засорять файл
_MAX_LOG_LINE = 250


def _trunc(s: str, max_len: int = _MAX_LOG_LINE) -> str:
    if not s or len(s) <= max_len:
        return s
    return s[:max_len] + "..."


# --------------------------------------------------
# Словари деталей
# --------------------------------------------------

# Негативные маркеры шапки / методики / вводных разделов — не считать началом таблицы повреждений
NEGATIVE_HEADER_MARKERS = [
    "общество с ограниченной ответственностью",
    "утверждаю",
    "вводная часть",
    "паспорт объекта",
    "на разрешение эксперта поставлены следующие вопросы",
    "используемые документы и материалы",
    "используемая нормативно-техническая литература",
    "используемая литература",
    "методы, применяемые в исследовании",
    "методы исследования",
    "применяемые термины",
    "термины",
    "исследование по вопросу №1",
    "исследование по вопросу n 1",
    "данные об амтс участников происшествия",
    "данные об эксперте",
]

# Если строка-кандидат сама похожа на заголовок раздела методики — не использовать как старт маркера
_STRONG_NEGATIVE_LINE_SUBSTRINGS = [
    "на разрешение эксперта поставлены",
    "используемые документы и материалы",
    "используемая нормативно-техническая литература",
    "методы, применяемые в исследовании",
    "применяемые термины",
    "исследование по вопросу №1",
    "исследование по вопросу n 1",
    "данные об амтс",
    "паспорт объекта",
    "вводная часть",
]

# Маркеры начала таблицы повреждений (всё до первого валидного вхождения игнорируется)
# Порядок в списке не важен — при поиске сортируем по длине (длинные раньше).
TABLE_START_MARKERS = [
    "таблица №1",
    "таблица n 1",
    "таблица № 1",
    "таблица 1",
    "таблица n1",
    "таблица  1",
    "описание повреждений по заключению эксперта",
    "№ наименование описание повреждений",
    "наименование описание повреждений",
    "перечень повреждений",
    "перечень дефектов",
    "перечень повреждённых",
    "перечень поврежденных",
    "наименование запасной части",
    "наименование детали",
    "характер повреждения",
    "приложение №1",
    "приложение n 1",
    "акт осмотра тс",
    "акт осмотра повреждений",
    "акт осмотра",
    "осмотр транспортного средства",
    "характер повреждений",
    "описание повреждений",
    "дефекты",
    "повреждения",
    "наименование детали",
]

# Строки-шапки таблицы (не попадают в описание)
TABLE_HEADER_PHRASES = [
    "№ наименование",
    "наименование описание повреждений",
    "описание повреждений примечание",
]

# Маркеры конца таблицы №1 — после них извлечение прекращается.
# Не включать общие фразы из методичек («определение стоимости», «калькуляция» в середине абзаца).
TABLE_END_MARKERS = [
    "по вопросу №2",
    "по вопросу № 2",
    "по вопросу №3",
    "по вопросу № 3",
    "по вопросу n 2",
    "по вопросу n 3",
    "таблица №2",
    "таблица № 2",
    "таблица №3",
    "таблица № 3",
    "таблица n 2",
    "таблица n 3",
    "таблица 2",
    "таблица 3",
    "исследование по вопросу №2",
    "исследование по вопросу № 2",
    "исследование по вопросу №3",
    "исследование по вопросу № 3",
]

# Дополнительно: конец таблицы только если строка короткая (заголовок раздела), не абзац методики
_TABLE_END_WEAK_PHRASES = [
    "характер ремонтного воздействия",
    "калькуляция №",
    "калькуляция n ",
]

# Допустимые ключевые слова в наименовании детали (иначе строка не добавляется)
VALID_PART_KEYWORDS = [
    "крыло",
    "дверь",
    "порог",
    "капот",
    "бампер",
    "диск",
    "подкрылок",
    "брызговик",
    "молдинг",
    "ручка",
    "пленка",
    "крепеж",
    "боковина",
    "арка",
    "фара",
    "фонарь",
    "стекло",
    "зеркало",
    "крыша",
    "стойка",
    "накладка",
    "облицовка",
    "решетк",
    "радиатор",
    "панель",
    "багажник",
    "кабина",
]

CAR_PARTS = [
    "крепеж двери переднее левое",
    "крепеж двери переднее правое",
    "крепеж двери передн. лев.",
    "крепеж двери передн. прав.",
    "крепеж двери задн. лев.",
    "крепеж двери задн. прав.",
    "молдинг рамы окна переднее левое",
    "молдинг рамы окна переднее правое",
    "молдинг рамы окна передн. лев.",
    "молдинг рамы окна передн. прав.",
    "пленка передн. лев. двери",
    "пленка передн. прав. двери",
    "ручка задн. двери лев. наружн.",
    "ручка задн. двери лев.",
    "ручка задн. двери прав. наружн.",
    "рама окна задн. лев.",
    "рама окна задн. прав.",
    "крепеж крыла переднее левое",
    "крепеж крыла переднее правое",
    "крепеж крыла заднее левое",
    "крепеж крыла заднее правое",
    "крепеж крыла передн. лев.",
    "крепеж крыла передн. прав.",
    "подкрылок переднее левое",
    "подкрылок переднее правое",
    "подкрылок заднее левое",
    "подкрылок заднее правое",
    "подкрылок передн. лев.",
    "подкрылок передн. прав.",
    "брызговик переднее левое",
    "брызговик переднее правое",
    "брызговик заднее левое",
    "брызговик заднее правое",
    "брызговик передн. лев.",
    "брызговик передн. прав.",
    "облицовка переднего бампера",
    "облицовка заднего бампера",
    "усилитель бампера",
    "крыло переднее левое",
    "крыло переднее правое",
    "крыло заднее левое",
    "крыло заднее правое",
    "крыло передн. лев.",
    "крыло передн. прав.",
    "крыло задн. лев.",
    "крыло задн. прав.",
    "дверь передняя левая",
    "дверь передняя правая",
    "дверь задняя левая",
    "дверь задняя правая",
    "дверь передн. лев.",
    "дверь передн. прав.",
    "дверь задн. лев.",
    "дверь задн. прав.",
    "диск колесный переднее левое",
    "диск колесный переднее правое",
    "диск колесный передн. лев.",
    "диск колесный передн. прав.",
    "диск колесный задн. лев.",
    "диск колесный задн. прав.",
    "боковина лев. задн.",
    "боковина прав. задн.",
    "бампер передн.",
    "бампер переди.",
    "бампер задн.",
    "передний бампер",
    "задний бампер",
    "крышка багажника",
    "решетка радиатора",
    "панель задка",
    "лобовое стекло",
    "ветровое стекло",
    "фара левая",
    "фара правая",
    "фонарь левый",
    "фонарь правый",
    "порог левый",
    "порог правый",
    "капот",
    "багажник",
    "крыло",
    "дверь",
    "крыша",
    "стекло",
    "фара",
    "фонарь",
    "панель",
    "стойка",
    "зеркало",
    "молдинг",
    "накладка",
    "облицовка",
    "подкрылок",
    "брызговик",
    "бампер",
    "диск",
    "колесо",
    "арка",
]

PART_DISPLAY: Dict[str, str] = {
    "крыло переднее левое": "Крыло передн. лев.",
    "крыло переднее правое": "Крыло передн. прав.",
    "крыло заднее левое": "Крыло задн. лев.",
    "крыло заднее правое": "Крыло задн. прав.",
    "крыло передн. лев.": "Крыло передн. лев.",
    "крыло передн. прав.": "Крыло передн. прав.",
    "крыло задн. лев.": "Крыло задн. лев.",
    "крыло задн. прав.": "Крыло задн. прав.",
    "дверь передняя левая": "Дверь передн. лев.",
    "дверь передняя правая": "Дверь передн. прав.",
    "дверь задняя левая": "Дверь задн. лев.",
    "дверь задняя правая": "Дверь задн. прав.",
    "дверь передн. лев.": "Дверь передн. лев.",
    "дверь передн. прав.": "Дверь передн. прав.",
    "дверь задн. лев.": "Дверь задн. лев.",
    "дверь задн. прав.": "Дверь задн. прав.",
    "подкрылок переднее левое": "Подкрылок передн. лев.",
    "подкрылок переднее правое": "Подкрылок передн. прав.",
    "подкрылок передн. лев.": "Подкрылок передн. лев.",
    "подкрылок передн. прав.": "Подкрылок передн. прав.",
    "брызговик переднее левое": "Брызговик передн. лев.",
    "брызговик переднее правое": "Брызговик передн. прав.",
    "брызговик передн. лев.": "Брызговик передн. лев.",
    "брызговик передн. прав.": "Брызговик передн. прав.",
    "крепеж крыла переднее левое": "Крепеж крыла передн. лев.",
    "крепеж крыла переднее правое": "Крепеж крыла передн. прав.",
    "крепеж крыла передн. лев.": "Крепеж крыла передн. лев.",
    "крепеж крыла передн. прав.": "Крепеж крыла передн. прав.",
    "крепеж двери передн. лев.": "Крепеж двери передн. лев.",
    "крепеж двери передн. прав.": "Крепеж двери передн. прав.",
    "крепеж двери задн. лев.": "Крепеж двери задн. лев.",
    "крепеж двери задн. прав.": "Крепеж двери задн. прав.",
    "молдинг рамы окна передн. лев.": "Молдинг рамы окна передн. лев.",
    "молдинг рамы окна передн. прав.": "Молдинг рамы окна передн. прав.",
    "пленка передн. лев. двери": "Пленка передн. лев. двери",
    "пленка передн. прав. двери": "Пленка передн. прав. двери",
    "ручка задн. двери лев. наружн.": "Ручка задн. двери лев. наружн.",
    "ручка задн. двери лев.": "Ручка задн. двери лев. наружн.",
    "ручка задн. двери прав. наружн.": "Ручка задн. двери прав. наружн.",
    "рама окна задн. лев.": "Рама окна задн. лев.",
    "рама окна задн. прав.": "Рама окна задн. прав.",
    "диск колесный передн. лев.": "Диск колесный передн. лев.",
    "диск колесный передн. прав.": "Диск колесный передн. прав.",
    "диск колесный задн. лев.": "Диск колесный задн. лев.",
    "диск колесный задн. прав.": "Диск колесный задн. прав.",
    "боковина лев. задн.": "Боковина лев. задн.",
    "боковина прав. задн.": "Боковина прав. задн.",
    "бампер передн.": "Бампер передн.",
    "бампер переди.": "Бампер передн.",
    "бампер задн.": "Бампер задн.",
    "передний бампер": "Передний бампер",
    "задний бампер": "Задний бампер",
    "фонарь левый": "Фонарь левый",
    "фонарь правый": "Фонарь правый",
    "фара левая": "Фара левая",
    "фара правая": "Фара правая",
    "порог левый": "Порог левый",
    "порог правый": "Порог правый",
    "капот": "Капот",
    "крышка багажника": "Крышка багажника",
    "лобовое стекло": "Лобовое стекло",
    "ветровое стекло": "Ветровое стекло",
    "решетка радиатора": "Решетка радиатора",
    "панель задка": "Панель задка",
}

PART_PATTERNS: List[Tuple[str, str]] = [
    (r"передн\w*\s+бампер", "передний бампер"),
    (r"задн\w*\s+бампер", "задний бампер"),
    (r"облицовк\w*\s+бампер", "облицовка переднего бампера"),
    (r"дверь\s+передн\.\s*лев", "дверь передн. лев."),
    (r"дверь\s+передн\.\s*прав", "дверь передн. прав."),
    (r"дверь\s+задн\.\s*лев", "дверь задн. лев."),
    (r"дверь\s+задн\.\s*прав", "дверь задн. прав."),
    (r"крыло\s+передн\.\s*лев", "крыло передн. лев."),
    (r"крыло\s+передн\.\s*прав", "крыло передн. прав."),
    (r"крыло\s+задн\.\s*лев", "крыло задн. лев."),
    (r"крыло\s+задн\.\s*прав", "крыло задн. прав."),
    (r"дверь\s+.*?\s+левая", "дверь передняя левая"),
    (r"дверь\s+.*?\s+правая", "дверь передняя правая"),
    (r"крыло\s+.*?\s+лев", "крыло переднее левое"),
    (r"крыло\s+.*?\s+прав", "крыло переднее правое"),
    (r"фонарь\s+.*?\s+лев", "фонарь левый"),
    (r"фонарь\s+.*?\s+прав", "фонарь правый"),
    (r"фара\s+.*?\s+лев", "фара левая"),
    (r"фара\s+.*?\s+прав", "фара правая"),
]

# Строки паспорта ТС / шапки дела (не строки таблицы повреждений)
_METADATA_LINE_PREFIXES = (
    "марка тс:",
    "марка, модель",
    "марка модель",
    "гос. номер",
    "гос номер",
    "год выпуска",
    "vin/",
    "дата дтп",
    "пробег,",
    "цвет, тип окраски",
    "регистр. знак",
    "регистрационный номерной",
    "птс/",
    "свид.о рег",
)

STOP_PHRASES = [
    "поскольку",
    "используемой выборке",
    "справочные ценовые данные",
    "расчет величины утс",
    "допустимые значения",
    "дефекты эксплуатации",
    "коррозионном повреждении",
    "составные части кузова",
    "признаки наличия перекоса",
    "устранение перекоса",
    "площади сколов",
    "не нарушающих защитных функций",
    "в расчет не включаются",
    "глава 3",
    "ем № 755-п",
    "ем n 755-п",
    "справочные данные",
    "выборке аналогичных ктс",
]

DAMAGE_KEYWORDS = [
    "поврежден",
    "повреждена",
    "повреждено",
    "повреждены",
    "повреждение",
    "повреждения",
    "деформация",
    "деформирован",
    "деформирована",
    "вмятина",
    "вмятины",
    "царапина",
    "царапины",
    "скол",
    "сколы",
    "трещина",
    "трещины",
    "разрыв",
    "разрывы",
    "задир",
    "задиры",
    "потертость",
    "потертости",
    "отрыв",
    "отрывы",
    "смещение",
    "смещения",
    "смятие",
    "смят",
    "надлом",
    "надломы",
    "перекос",
    "излом",
    "вытяжение",
    "нарушение",
]

MAX_PART_LINE_LENGTH = 140


# --------------------------------------------------
# Вспомогательные функции
# --------------------------------------------------

def normalize_text(text: str) -> str:
    text = text.lower()
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _find_part_index(haystack: str, part: str) -> int:
    """
    Позиция вхождения названия детали в нормализованной строке.
    Однословные названия ищутся только как целое слово, чтобы не ловить
    «арка» внутри «марка», «капот» внутри «капотный» и т.п.
    """
    p = part.strip()
    if not p or not haystack:
        return -1
    if " " in p:
        return haystack.find(p)
    m = re.search(
        r"(?<![а-яёa-z0-9])" + re.escape(p) + r"(?![а-яёa-z0-9])",
        haystack,
    )
    return m.start() if m else -1


def clean_text(text: str) -> str:
    text = text.replace("\xa0", " ").replace("\u202f", " ")
    return re.sub(r"\s+", " ", text).strip()


def split_into_lines(text: str) -> List[str]:
    if not text:
        return []
    lines = re.split(r"[\n\r]+", text)
    return [clean_text(line) for line in lines if clean_text(line)]


def is_table_end(line: str) -> bool:
    """
    Строка означает конец таблицы №1 (начало другого раздела).
    Извлечение должно остановиться (break).
    """
    stripped = clean_text(line)
    if not stripped:
        return False
    normalized = normalize_text(stripped)
    if any(marker in normalized for marker in TABLE_END_MARKERS):
        return True
    # «Калькуляция», «характер ремонтного…» только в коротких строках (заголовки), не в абзацах методики
    if len(normalized) <= 96:
        if any(marker in normalized for marker in _TABLE_END_WEAK_PHRASES):
            return True
    return False


def is_valid_part(part_name: str) -> bool:
    """Наименование детали должно содержать хотя бы одно из VALID_PART_KEYWORDS."""
    if not part_name:
        return False
    normalized = normalize_text(part_name)
    return any(kw in normalized for kw in VALID_PART_KEYWORDS)


def contains_damage_keyword(text: str) -> bool:
    normalized = normalize_text(text)
    return any(keyword in normalized for keyword in DAMAGE_KEYWORDS)


# Маркеры таблицы, которые часто встречаются в методике без реального перечня деталей
WEAK_TABLE_START_MARKERS = frozenset(
    {
        "повреждения",
        "дефекты",
        "характер повреждений",
        "описание повреждений",
    }
)


def is_methodological_damage_text(s: str) -> bool:
    """
    Определения терминов / методические абзацы («вмятины — повреждения, глубина которых…»),
    а не описание повреждений конкретных деталей ТС.
    """
    t = clean_text(s)
    if len(t) < 28:
        return False
    head = t[:260]
    if detect_car_part(head):
        return False
    n = normalize_text(t)
    if re.search(r"вмятин[аы]?\s*[—–\-]\s*поврежден", n):
        return True
    if re.search(r"царапин[аы]?\s*[—–\-]\s*след", n):
        return True
    if re.search(r"трещин[аы]?\s*[—–\-]\s*разрыв", n):
        return True
    if "представляют собой" in n and len(n) > 120 and ("поврежден" in n or "дефект" in n):
        return True
    if any(
        x in n
        for x in (
            "справочная база",
            "нормативно-техническая документация",
            "методика определения",
            "используемая литература",
        )
    ):
        return True
    return False


def _reference_only_pointer_paragraph(s: str) -> bool:
    """Указание «см. акт», без перечисления деталей в этом абзаце."""
    n = normalize_text(s)
    if "характеристик" in n and "указан" in n and ("акт" in n or "приложен" in n):
        if not detect_car_part(s):
            return True
    return False


def detect_car_part(text: str) -> Optional[str]:
    normalized = normalize_text(text)

    sorted_parts = sorted(CAR_PARTS, key=len, reverse=True)
    for part in sorted_parts:
        if _find_part_index(normalized, part) != -1:
            return part

    for pattern, canonical_name in PART_PATTERNS:
        if re.search(pattern, normalized):
            return canonical_name

    return None


def normalize_part_name(part_raw: str) -> str:
    key = normalize_text(part_raw)
    if key in PART_DISPLAY:
        return PART_DISPLAY[key]
    if not part_raw:
        return "Не определена"
    return part_raw[:1].upper() + part_raw[1:]


def is_table_header_line(line: str) -> bool:
    """Шапка таблицы (№ Наименование Описание...) — не попадает в описание."""
    stripped = clean_text(line)
    if not stripped or len(stripped) > 150:
        return False
    normalized = normalize_text(stripped)
    return any(phrase in normalized for phrase in TABLE_HEADER_PHRASES)


def should_skip_line(line: str) -> bool:
    stripped = clean_text(line)
    if not stripped:
        return True

    normalized = normalize_text(stripped)
    bullet_stripped = normalize_text(re.sub(r"^[•\-\*●▪]\s*", "", stripped))
    for pref in _METADATA_LINE_PREFIXES:
        if bullet_stripped.startswith(pref):
            return True

    if is_table_header_line(line):
        return True
    # Не пропускать строку, если это явная строка таблицы (номер + деталь) — иначе "16 Капот ... дефекты эксплуатации" вылетает из-за STOP_PHRASES
    if re.match(r"^\d+\s+", stripped) and any(
        kw in normalized for kw in VALID_PART_KEYWORDS
    ):
        return False
    if any(phrase in normalized for phrase in STOP_PHRASES):
        return True

    if re.fullmatch(r"[\d\s.,;:/\\()\-–—]+", normalized):
        return True

    return False


def _leftmost_part_match(line: str) -> tuple[Optional[str], str]:
    """
    Левое вхождение детали в строке и весь текст после неё (один фрагмент).
    """
    original = clean_text(line)
    normalized = normalize_text(original)

    if not normalized:
        return None, ""

    normalized_wo_num = re.sub(r"^\d+\s+", "", normalized)
    original_wo_num = re.sub(r"^\d+\s+", "", original)

    candidates: List[Tuple[int, int, str]] = []

    sorted_parts = sorted(CAR_PARTS, key=len, reverse=True)
    for part in sorted_parts:
        idx = _find_part_index(normalized_wo_num, part)
        if idx != -1:
            candidates.append((idx, idx + len(part), part))

    for pattern, canonical_name in PART_PATTERNS:
        m = re.search(pattern, normalized_wo_num)
        if m:
            candidates.append((m.start(), m.end(), canonical_name))

    if not candidates:
        return None, ""

    start, end, part_raw = min(candidates, key=lambda c: (c[0], -(c[1] - c[0])))

    inline_desc = clean_text(original_wo_num[end:])
    inline_desc = re.sub(r"^[\s\-–—,;:]+", "", inline_desc).strip()
    return part_raw, inline_desc


def extract_part_and_inline_description(line: str) -> tuple[Optional[str], str]:
    """
    Ищет деталь в строке и, если находит, пытается отделить оставшееся описание.
    Поддерживает строки вида:
    - '16 Капот сколы ЛКП'
    - 'Крыло передн. лев. вытяжение, деформация...'

    В строках с несколькими деталями выбирается **левое** вхождение (см. _leftmost_part_match).
    Для извлечения всех деталей подряд используйте extract_all_parts_inline_from_line.
    """
    return _leftmost_part_match(line)


def _split_inline_at_next_part(inline: str, current_part_raw: str) -> Tuple[str, str]:
    """
    Отрезает хвост inline, где после границы слов начинается другая деталь ТС.
    """
    if not inline:
        return "", ""
    cur_key = normalize_text(current_part_raw)
    n = len(inline)
    for i in range(1, n):
        if inline[i - 1] not in " \n\t;,":
            continue
        tail = inline[i:].lstrip()
        if len(tail) < 4:
            continue
        pr, _ = _leftmost_part_match(tail)
        if pr and normalize_text(pr) != cur_key:
            return clean_text(inline[:i]), tail
    return inline.strip(), ""


def extract_all_parts_inline_from_line(line: str) -> List[Tuple[str, str]]:
    """
    Все пары (сырое_имя_детали, описание) слева направо по одной строке таблицы/фрагменту.
    """
    work = clean_text(re.sub(r"^\d+\s+", "", clean_text(line)))
    if not work:
        return []
    out: List[Tuple[str, str]] = []
    safety = 0
    while work and safety < 40:
        safety += 1
        part_raw, inline = _leftmost_part_match(work)
        if not part_raw:
            if out:
                lp, ld = out[-1]
                out[-1] = (lp, clean_text(f"{ld} {work}".strip()))
            break
        if not is_valid_part(normalize_part_name(part_raw)):
            break
        first_desc, rest = _split_inline_at_next_part(inline, part_raw)
        desc_chunk = first_desc.strip() if first_desc.strip() else "-"
        out.append((part_raw, desc_chunk))
        work = rest.strip() if rest else ""
    return out


def _expand_semicolon_multiclause_lines(line: str) -> List[str]:
    """
    Если в одной строке несколько предложений вида «деталь — повреждение» через «;»,
    разбивает на подстроки для табличного разбора (экспертные перечисления в абзаце).
    """
    s = clean_text(line)
    if ";" not in s or len(s) > MAX_PART_LINE_LENGTH * 3:
        return [line]
    chunks = [clean_text(c) for c in s.split(";") if clean_text(c)]
    if len(chunks) < 2:
        return [line]
    has_sep = 0
    for ch in chunks:
        if detect_car_part(ch) is None:
            continue
        if (
            "—" in ch
            or "–" in ch
            or "−" in ch
            or re.search(r"\s-\s", ch)
            or contains_damage_keyword(ch)
            or _text_has_damage_stem(ch)
        ):
            has_sep += 1
    if has_sep >= 2:
        logger.debug(
            "Разбиение строки по «;» на %s фрагментов (multiclausal)",
            len(chunks),
        )
        return chunks
    return [line]


def find_fallback_table_start(lines: List[str]) -> Optional[int]:
    """
    Первая строка вида «№ + известная деталь», но не в ранней шапке и с признаками таблицы ниже.
    """
    min_line = 7
    for i, line in enumerate(lines):
        if i < min_line:
            continue
        s = clean_text(line)
        if not s or len(s) > MAX_PART_LINE_LENGTH:
            continue
        if should_skip_line(line):
            continue
        if _negative_context_for_start(lines, i):
            continue
        if not re.match(r"^\d{1,3}\s+", s):
            continue
        mnum = re.match(r"^(\d{1,3})\s+", s)
        if not mnum:
            continue
        try:
            n = int(mnum.group(1))
        except ValueError:
            continue
        if n > 150:
            continue
        part, _ = extract_part_and_inline_description(s)
        if not part:
            continue
        display = normalize_part_name(part)
        if not is_valid_part(display):
            continue
        sig = _table_like_signals(lines, i, window=32)
        if sig < 2:
            continue
        return i
    return None


BLOCK_START_MARKERS_SORTED = sorted(set(TABLE_START_MARKERS), key=len, reverse=True)


def _marker_hit_on_line(line: str) -> Optional[str]:
    n = normalize_text(line)
    if not n:
        return None
    for marker in BLOCK_START_MARKERS_SORTED:
        if marker in n:
            return marker
    return None


def _negative_context_for_start(lines: List[str], i: int) -> bool:
    lo = max(0, i - 12)
    hi = min(len(lines), i + 2)
    blob = normalize_text(" ".join(lines[lo:hi]))
    return any(neg in blob for neg in NEGATIVE_HEADER_MARKERS)


def _marker_candidate_line_excluded(line: str) -> bool:
    n = normalize_text(line)
    if not n:
        return False
    return any(sub in n for sub in _STRONG_NEGATIVE_LINE_SUBSTRINGS)


def _min_signals_for_marker_line(i: int) -> int:
    """Чем раньше в документе маркер — тем выше порог признаков таблицы ниже."""
    if i < 10:
        return 5
    if i < 18:
        return 4
    if i < 30:
        return 3
    if i < 50:
        return 2
    return 2


def _table_like_signals(lines: List[str], from_idx: int, window: int = 42) -> int:
    score = 0
    end = min(len(lines), from_idx + window)
    for j in range(from_idx, end):
        line = lines[j]
        if is_numbered_table_row(line):
            score += 3
            continue
        if should_skip_line(line):
            continue
        if is_part_name_line(line):
            score += 2 if contains_damage_keyword(line) else 1
    return score


def _damage_rich_zone_score(lines: List[str], from_idx: int, window: int = 48) -> int:
    """
    Оценка «зоны с реальными повреждениями»: номер + деталь, либо деталь + damage в одной строке.
    """
    score = 0
    end = min(len(lines), from_idx + window)
    for j in range(from_idx, end):
        ln = lines[j]
        c = clean_text(ln)
        if is_methodological_damage_text(ln) and not re.match(r"^\d+\s+", c):
            continue
        if should_skip_line(ln) and not re.match(r"^\d{1,3}\s+", c):
            continue
        if is_numbered_table_row(ln):
            score += 4
            continue
        p = detect_car_part(ln)
        if p and (contains_damage_keyword(ln) or _text_has_damage_stem(ln)):
            score += 3
        elif is_part_name_line(ln):
            score += 1
    return score


def _combined_zone_scan_score(lines: List[str], j: int, window: int = 32) -> tuple[int, int, int]:
    ts = _table_like_signals(lines, j, window)
    dr = _damage_rich_zone_score(lines, j, window + 10)
    return ts + min(dr, 14), ts, dr


def find_signal_window_scan_start(lines: List[str]) -> Optional[tuple[int, str]]:
    """
    Если маркеры не сработали — ищем строку, с которой в окне максимальны признаки таблицы повреждений.
    Не используем первые строки (шапка).
    """
    if len(lines) < 12:
        return None
    best_j = -1
    best_comb = -1
    best_ts = -1
    best_dr = -1
    scan_from = 10
    for j in range(scan_from, len(lines)):
        if _negative_context_for_start(lines, j):
            continue
        comb, ts, dr = _combined_zone_scan_score(lines, j, 30)
        if comb > best_comb or (comb == best_comb and j > best_j):
            best_comb = comb
            best_j = j
            best_ts = ts
            best_dr = dr
    if best_j < 0:
        return None
    if best_comb >= 8:
        logger.info(
            "[damage_extract] signal_window_scan: line=%s combined=%s table_like=%s damage_rich=%s",
            best_j,
            best_comb,
            best_ts,
            best_dr,
        )
        return best_j, "signal_window_scan"
    if best_comb >= 5 and best_j >= 22:
        logger.info(
            "[damage_extract] signal_window_scan_weak: line=%s combined=%s table_like=%s damage_rich=%s",
            best_j,
            best_comb,
            best_ts,
            best_dr,
        )
        return best_j, "signal_window_scan_weak"
    return None


def find_smart_damage_block_start(lines: List[str]) -> tuple[int, str]:
    """
    Начало блока повреждений: маркеры + негативный контекст + достаточные признаки таблицы ниже.
    """
    if not lines:
        return 0, "empty"

    candidates: List[tuple[int, str]] = []
    for i, line in enumerate(lines):
        mk = _marker_hit_on_line(line)
        if mk:
            candidates.append((i, mk))

    for i, mk in candidates:
        if _marker_candidate_line_excluded(line=lines[i]):
            logger.info(
                "Пропуск маркера (строка в зоне методики/вопросов): line_index=%s marker=%s",
                i,
                mk,
            )
            continue
        if _negative_context_for_start(lines, i):
            logger.info(
                "Пропуск старта таблицы (негативный контекст): line_index=%s marker=%s",
                i,
                mk,
            )
            continue
        start_parse = i + 1
        sig = _table_like_signals(lines, start_parse)
        need = _min_signals_for_marker_line(i)
        dr = _damage_rich_zone_score(lines, start_parse)
        if mk in WEAK_TABLE_START_MARKERS:
            if dr < 4 or sig < max(2, need - 1):
                logger.info(
                    "Пропуск слабого маркера (мало damage-rich зоны): line_index=%s marker=%s "
                    "table_signals=%s need=%s damage_rich=%s",
                    i,
                    mk,
                    sig,
                    need,
                    dr,
                )
                continue
        elif sig < need:
            logger.info(
                "Пропуск старта (недостаточно признаков таблицы): line_index=%s marker=%s "
                "signals=%s need=%s damage_rich=%s",
                i,
                mk,
                sig,
                need,
                dr,
            )
            continue
        elif i < 30 and dr < 2:
            logger.info(
                "Пропуск раннего старта без damage-rich подтверждения: line_index=%s marker=%s "
                "signals=%s damage_rich=%s",
                i,
                mk,
                sig,
                dr,
            )
            continue
        logger.info(
            "[damage_extract] Принят старт таблицы: line_index=%s marker=%s table_signals=%s "
            "damage_rich=%s preview_next=%s",
            i,
            mk,
            sig,
            dr,
            _preview_lines_window(lines, min(start_parse, len(lines) - 1), radius=2, max_chars=220),
        )
        return start_parse, mk

    fb = find_fallback_table_start(lines)
    if fb is not None:
        return fb, "fallback_numbered_row"

    scan = find_signal_window_scan_start(lines)
    if scan is not None:
        return scan[0], scan[1]

    return 0, "no_table_marker"


def _preview_lines_window(lines: List[str], center: int, radius: int = 3, max_chars: int = 280) -> str:
    lo = max(0, center - radius)
    hi = min(len(lines), center + radius + 1)
    chunk = " ¦ ".join(lines[lo:hi])
    return _trunc(chunk, max_chars)


# Якоря narrative-блоков (нормализованный текст)
_NARRATIVE_INTRO_ANCHORS = [
    "в акте осмотра зафиксированы следующие повреждения",
    "зафиксированы следующие повреждения",
    "имеются повреждения",
    "имеется повреждение",
    "выявлены повреждения",
    "выявлено повреждение",
    "установлены повреждения",
    "установлено повреждение",
    "на транспортном средстве установлены",
    "характеристики повреждений указаны в акте осмотра",
    "характеристики повреждений указаны",
    "описание выявленных повреждений",
]

_PROXIMITY_DAMAGE_STEMS = (
    "поврежден",
    "деформац",
    "вмятин",
    "царапин",
    "скол",
    "трещин",
    "задир",
    "потерт",
    "разрыв",
    "излом",
    "смещен",
    "отрыв",
    "вытяж",
    "дефект",
)


def _text_has_damage_stem(s: str) -> bool:
    n = normalize_text(s)
    if contains_damage_keyword(s):
        return True
    return any(st in n for st in _PROXIMITY_DAMAGE_STEMS)


def _collect_document_line_diagnostics(lines: List[str], text: str) -> dict[str, Any]:
    lines_with_part = 0
    lines_with_damage_kw = 0
    for line in lines:
        if detect_car_part(line):
            lines_with_part += 1
        if contains_damage_keyword(line) or _text_has_damage_stem(line):
            lines_with_damage_kw += 1
    return {
        "lines_with_part": lines_with_part,
        "lines_with_damage_kw": lines_with_damage_kw,
        "text_has_damage_kw": bool(text and _text_has_damage_stem(text)),
    }


def _extract_rows_proximity_part_damage(
    text: str,
    source_filename: str,
    seen: set[tuple[str, str]],
) -> List[Dict[str, Any]]:
    """Деталь + повреждение в окне ~200 символов (без таблицы)."""
    rows: List[Dict[str, Any]] = []
    tn = normalize_text(text.replace("\r", "\n"))
    if len(tn) < 20:
        return rows
    for part in sorted(CAR_PARTS, key=len, reverse=True):
        if len(part) < 3:
            continue
        start = 0
        guard = 0
        while start < len(tn) and guard < 800:
            guard += 1
            sub = tn[start:]
            rel = _find_part_index(sub, part)
            if rel < 0:
                break
            abs_pos = start + rel
            win = tn[abs_pos : abs_pos + min(220, len(tn) - abs_pos)]
            if _text_has_damage_stem(win):
                disp = normalize_part_name(part)
                if is_valid_part(disp):
                    tail = win[len(part) :].strip()
                    desc = clean_text(tail) if len(tail) >= 4 else clean_text(win)
                    if len(desc) < 4:
                        desc = "повреждение (извлечено из текста)"
                    key = (disp, desc[:140])
                    if key not in seen:
                        seen.add(key)
                        rows.append(
                            {
                                "part_name": disp,
                                "damage_description": desc[:2000],
                                "expert_comment": "-",
                                "source_filename": source_filename,
                            }
                        )
            start = abs_pos + max(2, len(part) // 2)
    return rows


def _extract_rows_narrative_intros(
    text: str,
    source_filename: str,
    seen: set[tuple[str, str]],
) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    tn = normalize_text(text.replace("\r", "\n"))
    for anchor in _NARRATIVE_INTRO_ANCHORS:
        if anchor not in tn:
            continue
        idx = tn.find(anchor)
        chunk = tn[idx : idx + 3200]
        for piece in re.split(r"[;\n•·|]", chunk):
            piece = clean_text(piece)
            if len(piece) < 12:
                continue
            part = detect_car_part(piece)
            if not part:
                continue
            if not _text_has_damage_stem(piece):
                continue
            disp = normalize_part_name(part)
            if not is_valid_part(disp):
                continue
            key = (disp, piece[:140])
            if key in seen:
                continue
            seen.add(key)
            rows.append(
                {
                    "part_name": disp,
                    "damage_description": piece[:2000],
                    "expert_comment": "-",
                    "source_filename": source_filename,
                }
            )
    return rows


_NARRATIVE_LEAD_PHRASES = [
    "на транспортном средстве выявлены следующие повреждения",
    "на транспортном средстве выявлены",
    "на транспортном средстве установлены",
    "выявлены следующие повреждения",
    "имеются повреждения",
    "имеется повреждение",
    "установлены повреждения",
    "установлено повреждение",
    "повреждены ",
    "деформированы ",
    "следующие элементы имеют",
    "элементы кузова имеют",
]


def _narrative_clauses_from_blob(
    blob: str,
    source_filename: str,
    seen: set[tuple[str, str]],
    stats: dict[str, Any],
) -> List[Dict[str, Any]]:
    """Разбор фрагмента с перечислениями «деталь — повреждение», списки через ; и запятую."""
    rows: List[Dict[str, Any]] = []
    for raw in re.split(r"[;\n]+", blob):
        piece = clean_text(raw)
        if len(piece) < 10:
            continue
        stats["segments"] = stats.get("segments", 0) + 1
        if is_methodological_damage_text(piece):
            stats["dropped_methodology"] = stats.get("dropped_methodology", 0) + 1
            continue
        if _reference_only_pointer_paragraph(piece):
            stats["dropped_reference_only"] = stats.get("dropped_reference_only", 0) + 1
            continue

        dash_split = None
        for d in ("—", "–", "−"):
            if d in piece:
                dash_split = piece.split(d, 1)
                break
        if dash_split is None and re.search(r"\s-\s", piece):
            dash_split = re.split(r"\s-\s", piece, 1)

        if dash_split and len(dash_split) == 2:
            left, right = dash_split[0].strip(), dash_split[1].strip()
            if len(right) < 3:
                continue
            if not (_text_has_damage_stem(right) or contains_damage_keyword(right + left)):
                continue
            left_chunks = re.split(r",|\s+и\s+", left)
            for seg in left_chunks:
                seg = clean_text(seg)
                if len(seg) < 3:
                    continue
                part = detect_car_part(seg)
                if not part:
                    continue
                disp = normalize_part_name(part)
                if not is_valid_part(disp):
                    continue
                desc = right[:2000]
                key = (disp, desc[:140])
                if key in seen:
                    continue
                seen.add(key)
                rows.append(
                    {
                        "part_name": disp,
                        "damage_description": desc,
                        "expert_comment": "-",
                        "source_filename": source_filename,
                    }
                )
            continue

        part = detect_car_part(piece)
        if part and (_text_has_damage_stem(piece) or contains_damage_keyword(piece)):
            disp = normalize_part_name(part)
            if not is_valid_part(disp):
                continue
            key = (disp, piece[:140])
            if key in seen:
                continue
            seen.add(key)
            rows.append(
                {
                    "part_name": disp,
                    "damage_description": piece[:2000],
                    "expert_comment": "-",
                    "source_filename": source_filename,
                }
            )
    return rows


def extract_damages_from_narrative_text(
    text: str,
    source_filename: str,
) -> tuple[List[Dict[str, Any]], str, dict[str, Any]]:
    """
    Извлечение повреждений из экспертного narrative (абзацы, вводные фразы, списки).
    Вызывается после table и fallback_text.
    """
    stats: dict[str, Any] = {
        "segments": 0,
        "dropped_methodology": 0,
        "dropped_reference_only": 0,
        "lead_hits": 0,
    }
    rows: List[Dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    if not text or not str(text).strip():
        return rows, "empty_text", stats

    flat = text.replace("\r", "\n")
    for para in re.split(r"\n\s*\n+", flat):
        p = clean_text(para)
        if len(p) < 25:
            continue
        if is_methodological_damage_text(p):
            stats["dropped_methodology"] += 1
            logger.info(
                "[damage_extract] narrative: пропуск абзаца (методика), preview=%s",
                _trunc(p, 160),
            )
            continue
        if _reference_only_pointer_paragraph(p):
            stats["dropped_reference_only"] += 1
            logger.info(
                "[damage_extract] narrative: пропуск абзаца (только отсылка к акту), preview=%s",
                _trunc(p, 160),
            )
            continue
        rows.extend(_narrative_clauses_from_blob(p, source_filename, seen, stats))

    fl = flat.lower().replace("ё", "е")
    for lead in _NARRATIVE_LEAD_PHRASES:
        lead_n = lead.strip().lower().replace("ё", "е")
        start = 0
        while True:
            idx = fl.find(lead_n, start)
            if idx < 0:
                break
            stats["lead_hits"] += 1
            chunk = flat[idx : idx + min(4200, len(flat) - idx)]
            rows.extend(_narrative_clauses_from_blob(chunk, source_filename, seen, stats))
            start = idx + max(len(lead_n), 1)

    frag_re = re.compile(
        r"(?i)((?:имеются|имеется|выявлены|выявлено|установлены|установлено)\s[^.\n]{5,320}?(?:поврежден|дефект)[^.\n]{0,280})",
        re.DOTALL,
    )
    for m in frag_re.finditer(flat):
        frag = clean_text(m.group(1))
        if len(frag) < 18 or is_methodological_damage_text(frag):
            stats["dropped_methodology"] += 1
            continue
        rows.extend(_narrative_clauses_from_blob(frag, source_filename, seen, stats))

    n0 = len(rows)
    rows.extend(_extract_rows_narrative_intros(text, source_filename, seen))
    if len(rows) > n0:
        logger.info(
            "[damage_extract] narrative: intro_anchors добавили %s строк",
            len(rows) - n0,
        )
    n1 = len(rows)
    rows.extend(_extract_rows_proximity_part_damage(text, source_filename, seen))
    if len(rows) > n1:
        logger.info(
            "[damage_extract] narrative: proximity добавили %s строк",
            len(rows) - n1,
        )

    if not rows:
        return (
            rows,
            (
                f"narrative_empty: methodology_drops={stats['dropped_methodology']} "
                f"ref_only={stats['dropped_reference_only']} segments={stats['segments']} "
                f"lead_hits={stats['lead_hits']}"
            ),
            stats,
        )
    return rows, f"narrative_ok_rows={len(rows)}", stats


def extract_damages_fallback_text(text: str, source_filename: str) -> tuple[List[Dict[str, Any]], str]:
    """
    Извлечение повреждений из свободного текста, если табличный разбор не дал строк.
    Возвращает (rows, причина_пустого_результата для логов).
    """
    rows: List[Dict[str, Any]] = []
    if not text or not str(text).strip():
        return rows, "empty_text"

    lines = split_into_lines(text)
    seen: set[tuple[str, str]] = set()
    phases_hit: List[str] = []

    sep_re = re.compile(r"^(.{2,95}?)\s*[-–—:]\s*(.{8,500})$")

    for line in lines:
        s = clean_text(line)
        if len(s) < 10 or len(s) > 600:
            continue
        m = sep_re.match(s)
        if m:
            left_raw, right = m.group(1).strip(), m.group(2).strip()
            if is_methodological_damage_text(s):
                continue
            part = detect_car_part(left_raw)
            if not part:
                continue
            if not (
                contains_damage_keyword(right)
                or any(
                    kw in normalize_text(right)
                    for kw in ("замен", "окрас", "ремонт", "восстанов", "рихтов", "подкрас")
                )
            ):
                continue
            disp = normalize_part_name(part)
            if not is_valid_part(disp):
                continue
            key = (disp, right[:120])
            if key in seen:
                continue
            seen.add(key)
            rows.append(
                {
                    "part_name": disp,
                    "damage_description": right[:2000],
                    "expert_comment": "-",
                    "source_filename": source_filename,
                }
            )
    if rows:
        phases_hit.append("sep_colon")

    # Одна строка PDF с перечислением через «;» (часто без переводов строк)
    st_sc = {"segments": 0, "dropped_methodology": 0, "dropped_reference_only": 0}
    n_sc = len(rows)
    for line in lines:
        s = clean_text(line)
        if ";" not in s or len(s) < 30:
            continue
        if is_methodological_damage_text(s):
            continue
        rows.extend(_narrative_clauses_from_blob(s, source_filename, seen, st_sc))
    if len(rows) > n_sc:
        phases_hit.append("semicolon_in_line")

    for line in lines:
        s = clean_text(line)
        if len(s) < 15 or len(s) > MAX_PART_LINE_LENGTH + 120:
            continue
        if should_skip_line(s):
            continue
        if is_methodological_damage_text(s):
            continue
        if not contains_damage_keyword(s) and not _text_has_damage_stem(s):
            continue
        part = detect_car_part(s)
        if not part:
            continue
        disp = normalize_part_name(part)
        if not is_valid_part(disp):
            continue
        key = (disp, s[:120])
        if key in seen:
            continue
        seen.add(key)
        rows.append(
            {
                "part_name": disp,
                "damage_description": s[:2000],
                "expert_comment": "-",
                "source_filename": source_filename,
            }
        )
    if rows and "sep_colon" not in phases_hit:
        phases_hit.append("line_part_damage")

    diag = _collect_document_line_diagnostics(lines, text)
    if not rows:
        reason = (
            f"fallback_0_rows: phases_tried={phases_hit or ['all']}; "
            f"lines_with_part={diag['lines_with_part']}; "
            f"lines_with_damage_kw={diag['lines_with_damage_kw']}; "
            f"text_has_damage_kw={diag['text_has_damage_kw']}"
        )
        return rows, reason
    return rows, f"ok_phases={'+'.join(phases_hit) or 'mixed'}"


def is_numbered_table_row(line: str) -> bool:
    """
    Строка начинается с номера и содержит деталь — однозначно новая строка таблицы.
    Предыдущая строка должна закрываться.
    """
    stripped = clean_text(line)
    if not stripped or len(stripped) > MAX_PART_LINE_LENGTH:
        return False
    if not re.match(r"^\d+\s+", stripped):
        return False
    part, _ = extract_part_and_inline_description(line)
    return part is not None


def is_part_name_line(line: str) -> bool:
    """
    Строка считается строкой-деталью (начало новой строки таблицы), если:
    - есть распознанная деталь
    - строка не слишком длинная
    - желательно начинается с номера (^\d+\s+), но не обязательно
    """
    if not line:
        return False
    if len(clean_text(line)) > MAX_PART_LINE_LENGTH:
        return False
    part, _ = extract_part_and_inline_description(line)
    return part is not None


def should_attach_to_current_row(line: str) -> bool:
    """
    Нужно ли приклеивать строку к текущему описанию повреждений.
    """
    if should_skip_line(line):
        return False
    if is_part_name_line(line):
        return False
    if is_methodological_damage_text(line):
        return False
    return contains_damage_keyword(line) or len(clean_text(line)) <= 180


# Начало новой строки таблицы: начало строки ИЛИ разделитель + номер + пробел + заглавная буква
_EMBEDDED_ROW_START_PATTERN = re.compile(
    r"(?=(?:^|[\s\)\]\}\-–—,;:])\d+\s+[А-ЯA-ZЁ])"
)


def split_embedded_row_starts(line: str) -> List[str]:
    """
    Ищет внутри строки начала новых табличных записей:
    начало строки ИЛИ разделитель + номер + пробел + заглавная буква.
    """
    if not line or not line.strip():
        return [line] if line else []

    line = clean_text(line)

    # Если OCR/PDF склеил конец одной записи и номер следующей:
    # "... 755-П)9 Ручка ..." -> "... 755-П) 9 Ручка ..."
    line = re.sub(r"([)\]}\-–—,;:])(\d+\s+[А-ЯA-ZЁ])", r"\1 \2", line)

    positions = sorted(set(m.start() for m in _EMBEDDED_ROW_START_PATTERN.finditer(line)))
    if not positions:
        return [line]

    parts: List[str] = []
    for i, start in enumerate(positions):
        end = positions[i + 1] if i + 1 < len(positions) else len(line)
        chunk = line[start:end].strip()
        # Убрать ведущие разделители, чтобы ") 9 Ручка..." стало "9 Ручка..."
        chunk = re.sub(r"^[\s\)\]\}\-–—,;:]+", "", chunk)
        if chunk:
            parts.append(chunk)

    return parts if parts else [line]


# Маркеры жёсткой остановки таблицы №1: обрезаем строку до этого места и прекращаем извлечение
_TABLE_END_TRIM_MARKERS = [
    "по вопросу №2",
    "по вопросу № 2",
    "по вопросу n 2",
    "по вопросу n2",
    "таблица №2",
    "таблица № 2",
    "таблица n 2",
    "таблица n2",
]


def trim_at_table_end(line: str) -> Tuple[str, bool]:
    """
    Если в строке найдён маркер конца таблицы («По вопросу №2», «Таблица №2» и т.п.):
    возвращает (строка обрезанная до маркера, True). Иначе (исходная строка, False).
    """
    min_pos: Optional[int] = None
    for marker in _TABLE_END_TRIM_MARKERS:
        m = re.search(re.escape(marker), line, re.IGNORECASE)
        if m and (min_pos is None or m.start() < min_pos):
            min_pos = m.start()
    if min_pos is None or min_pos == 0:
        return line, False
    return clean_text(line[:min_pos]), True


# --------------------------------------------------
# Построение таблицы
# --------------------------------------------------

def _build_rows_from_lines(lines: List[str], source_filename: str) -> List[Dict[str, Any]]:
    """
    Проходит по строкам и собирает табличные строки:
    - строка с деталью начинает новую строку таблицы
    - если в той же строке есть описание, оно сразу добавляется
    - следующие строки приклеиваются к описанию, пока не встретится новая деталь
    """
    rows: List[Dict[str, Any]] = []
    current_row: Optional[Dict[str, Any]] = None

    def flush_current_row() -> None:
        nonlocal current_row
        if not current_row:
            return

        part_name = current_row.get("part_name", "")
        if not is_valid_part(part_name):
            current_row = None
            return

        desc = clean_text(current_row.get("damage_description", ""))
        if not desc:
            current_row["damage_description"] = "-"
        else:
            current_row["damage_description"] = desc

        rows.append(current_row)
        current_row = None

    stop_extraction = False
    logger.debug("Начинаем разбор строк таблицы")

    for line in lines:
        if is_table_end(line):
            logger.debug("Обнаружен конец таблицы №1")
            break
        if stop_extraction:
            break

        logger.debug("Исходная строка: %s", _trunc(line))

        for logical_line in _expand_semicolon_multiclause_lines(line):
            parts = split_embedded_row_starts(logical_line)
            logger.debug(
                "После split_embedded_row_starts (%s фрагментов): %s",
                len(parts),
                [_trunc(p) for p in parts] if len(parts) > 1 else parts,
            )

            for part in parts:
                part, stop_after = trim_at_table_end(part)
                if not part or not part.strip():
                    if stop_after and not stop_extraction:
                        logger.debug("Маркер конца таблицы в фрагменте, обрезка")
                        stop_extraction = True
                    continue

                if should_skip_line(part):
                    logger.debug("Строка пропущена: %s", _trunc(part))
                    if stop_after and not stop_extraction:
                        logger.debug("Маркер конца таблицы в фрагменте, обрезка")
                        stop_extraction = True
                    continue
                if is_methodological_damage_text(part):
                    logger.info(
                        "[damage_extract] Отброшен фрагмент (методика/определение): %s",
                        _trunc(part, 180),
                    )
                    if stop_after and not stop_extraction:
                        stop_extraction = True
                    continue

                pairs = extract_all_parts_inline_from_line(part)
                logger.debug(
                    "Распознано: pairs=%s | preview=%s",
                    len(pairs),
                    _trunc(
                        "; ".join(f"{normalize_part_name(a)}:{b[:40]}" for a, b in pairs[:4]),
                        200,
                    )
                    if pairs
                    else _trunc(part, 120),
                )

                if pairs:
                    for praw, idesc in pairs:
                        flush_current_row()
                        display_name = normalize_part_name(praw)
                        if is_valid_part(display_name):
                            current_row = {
                                "part_name": display_name,
                                "damage_description": idesc if idesc and idesc != "-" else "",
                                "expert_comment": "-",
                                "source_filename": source_filename,
                            }
                            logger.debug("Создаём строку таблицы: %s", display_name)
                        else:
                            logger.debug("Строка отброшена (невалидная деталь): %s", display_name)
                            current_row = None
                    if stop_after and not stop_extraction:
                        logger.debug("Маркер конца таблицы в фрагменте, обрезка")
                        stop_extraction = True
                    continue

                if current_row and should_attach_to_current_row(part):
                    existing = current_row.get("damage_description", "")
                    if existing and existing != "-":
                        current_row["damage_description"] = f"{existing} {clean_text(part)}"
                    else:
                        current_row["damage_description"] = clean_text(part)
                    logger.debug("Добавляем описание: %s", part[:80] + "..." if len(part) > 80 else part)

                if stop_after and not stop_extraction:
                    logger.debug("Маркер конца таблицы в фрагменте, обрезка")
                    stop_extraction = True

        if stop_extraction:
            break

    flush_current_row()
    return rows


# --------------------------------------------------
# Нормализация строк damage_table: 1 деталь — 1 описание
# --------------------------------------------------

_ANALYTICAL_TRUNCATION_PHRASES: Tuple[str, ...] = (
    "пришли к выводу",
    "в рассматриваемом случае",
    "не могли быть образованы",
    "специалисты",
    "причинно-следственной связи",
    "причинно следственной связи",
    # «анализ» — только как отдельное слово (границы), см. ниже
)

_ANALYTICAL_TRUNCATION_WHOLE_WORDS = frozenset({"анализ"})

_GARBAGE_DESCRIPTION_RES = (
    re.compile(r"ис\s+следуемого\s+тс", re.IGNORECASE),
    re.compile(r"исследуемого\s+тс", re.IGNORECASE),
)


def _truncate_analytical_tail(text: str) -> str:
    """Обрезает описание до аналитических вставок эксперта."""
    if not text:
        return text
    low = text.lower()
    cut = len(text)
    for phrase in _ANALYTICAL_TRUNCATION_PHRASES:
        idx = low.find(phrase)
        if idx != -1 and idx < cut:
            cut = idx
    for w in _ANALYTICAL_TRUNCATION_WHOLE_WORDS:
        for m in re.finditer(r"(?<![а-яёa-z])" + re.escape(w) + r"(?![а-яёa-z])", low):
            if m.start() < cut:
                cut = m.start()
    if cut >= len(text):
        return text
    return clean_text(text[:cut])


def _strip_garbage_phrases(text: str) -> str:
    t = text
    for rx in _GARBAGE_DESCRIPTION_RES:
        t = rx.sub(" ", t)
    return clean_text(t)


def _dedupe_semicolon_chunks(text: str) -> str:
    """Убирает повторяющиеся фрагменты, разделённые «;»."""
    parts = [clean_text(p) for p in re.split(r"\s*;\s*", text) if clean_text(p)]
    if len(parts) <= 1:
        return text.strip()
    seen: set[str] = set()
    out: List[str] = []
    for p in parts:
        k = normalize_text(p)
        if len(k) < 2:
            continue
        if k in seen:
            continue
        seen.add(k)
        out.append(p)
    return "; ".join(out) if out else text.strip()


def _clean_damage_description_text(text: str) -> str:
    """Очистка описания повреждения от аналитики и мусора, компактные дубликаты."""
    if not text or text == "-":
        return "-"
    t = _truncate_analytical_tail(text)
    t = _strip_garbage_phrases(t)
    t = _dedupe_semicolon_chunks(t)
    t = clean_text(re.sub(r"\s+", " ", t))
    if not t:
        return "-"
    return t[:2000]


def _pieces_from_description(desc: str) -> List[str]:
    """Дробит описание, если в нём явно несколько клауз с деталями."""
    if not desc or desc == "-":
        return [desc] if desc else []
    d = clean_text(desc)
    chunks = [clean_text(x) for x in re.split(r"\s*;\s*", d) if clean_text(x)]
    if len(chunks) >= 2:
        with_parts = sum(1 for x in chunks if _leftmost_part_match(x)[0])
        if with_parts >= 2:
            return chunks
    if "," in d:
        cand = [clean_text(x) for x in re.split(r"\s*,\s*", d) if clean_text(x)]
        if len(cand) >= 2:
            with_parts = sum(1 for x in cand if _leftmost_part_match(x)[0])
            if with_parts >= 2:
                return cand
    return [d]


def _split_single_row_into_atomic_rows(row: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Если в описании несколько деталей (через ; или ,), разбивает на отдельные строки.
    """
    part_name = row.get("part_name") or ""
    desc = row.get("damage_description") or ""
    if not desc or desc == "-":
        return [row]
    pieces = _pieces_from_description(desc)
    if len(pieces) <= 1:
        return [row]

    src = row.get("source_filename", "")
    ec = row.get("expert_comment", "-")
    parsed: List[Tuple[str, str]] = []
    for p in pieces:
        pr, dr = _leftmost_part_match(p)
        disp = normalize_part_name(pr) if pr else part_name
        if pr and is_valid_part(disp):
            parsed.append((disp, (dr or "-").strip() or "-"))
        else:
            parsed.append((part_name, p))

    groups: Dict[str, List[str]] = {}
    order: List[str] = []
    for disp, dmg in parsed:
        if disp not in groups:
            groups[disp] = []
            order.append(disp)
        groups[disp].append(dmg)

    if len(order) == 1:
        merged = "; ".join(groups[order[0]])
        merged = _dedupe_semicolon_chunks(merged)
        merged = clean_text(merged) or "-"
        return [{**row, "part_name": order[0], "damage_description": merged}]

    out: List[Dict[str, Any]] = []
    for disp in order:
        chunk = "; ".join(groups[disp])
        chunk = _dedupe_semicolon_chunks(chunk)
        out.append(
            {
                "part_name": disp,
                "damage_description": chunk or "-",
                "expert_comment": ec,
                "source_filename": src,
            }
        )
    return out


def _dedupe_normalized_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: set[tuple[str, str]] = set()
    out: List[Dict[str, Any]] = []
    for r in rows:
        pn = r.get("part_name") or ""
        ds = normalize_text(r.get("damage_description") or "")
        key = (normalize_text(pn), ds)
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out


def normalize_damage_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Пост-обработка: разбиение смешанных строк, очистка описаний, удаление дублей.
    Цель: одна строка — одна деталь — одно (короткое) описание повреждения.
    """
    if not rows:
        return []
    n_in = len(rows)
    atomic: List[Dict[str, Any]] = []
    for row in rows:
        atomic.extend(_split_single_row_into_atomic_rows(row))
    cleaned: List[Dict[str, Any]] = []
    for row in atomic:
        d = _clean_damage_description_text(row.get("damage_description") or "")
        cleaned.append({**row, "damage_description": d})
    deduped = _dedupe_normalized_rows(cleaned)
    if len(deduped) != n_in:
        logger.info(
            "[damage_extract] normalize_damage_rows: %s -> %s строк (разбиение/очистка/дедуп)",
            n_in,
            len(deduped),
        )
    return deduped


def _merge_consecutive_duplicates(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Аккуратно объединяет только подряд идущие строки с одинаковой деталью и одинаковым source_filename.
    Не склеивает всё глобально по всему документу.
    """
    if not rows:
        return []

    merged: List[Dict[str, Any]] = [rows[0]]

    for row in rows[1:]:
        prev = merged[-1]

        same_part = prev.get("part_name") == row.get("part_name")
        same_source = prev.get("source_filename") == row.get("source_filename")

        if same_part and same_source:
            prev_desc = clean_text(prev.get("damage_description", ""))
            row_desc = clean_text(row.get("damage_description", ""))

            if row_desc and row_desc != "-" and row_desc not in prev_desc:
                if prev_desc and prev_desc != "-":
                    prev["damage_description"] = f"{prev_desc} {row_desc}"
                else:
                    prev["damage_description"] = row_desc
        else:
            merged.append(row)

    return merged


def _assign_row_numbers(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    for i, row in enumerate(rows, start=1):
        row["row_no"] = i
    return rows


# --------------------------------------------------
# Публичный API
# --------------------------------------------------

def extract_damages_from_texts(text_items: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Извлекает повреждения в табличном формате из текстов документов.

    Вход:
    [
        {
            "document_id": 1,
            "filename": "report.pdf",
            "text": "...",
            "doc_type": "inspection_report"  # опционально, для логов
        }
    ]

    Выход:
    {
        "rows": [...],
        "summary": {"count": N, "extraction_mode": "table"|"fallback_text"|"narrative_text"|"none"},
        "warnings": [...]
    }

    Перед нумерацией строк применяется normalize_damage_rows (разбиение смешанных описаний,
    обрезка аналитики, дедупликация).
    """
    warnings: List[str] = []
    all_rows: List[Dict[str, Any]] = []
    had_table_rows = False
    had_fallback_rows = False
    had_narrative_rows = False

    if not text_items:
        warnings.append("No text items were provided for damage extraction.")
        return {
            "rows": [],
            "summary": {"count": 0, "extraction_mode": "none"},
            "warnings": warnings,
        }

    for item in text_items:
        text = item.get("text", "")
        filename = item.get("filename", "unknown")
        doc_id = item.get("document_id")
        doc_type = item.get("doc_type") or "unknown"

        if not text or not str(text).strip():
            w = f"No extracted text in document: {filename} (document_id={doc_id}, doc_type={doc_type})"
            warnings.append(w)
            logger.info("[damage_extract] Пропуск документа: нет текста | %s", w)
            continue

        lines = split_into_lines(text)
        logger.info(
            "[damage_extract] document_id=%s filename=%s doc_type=%s lines=%s text_len=%s",
            doc_id,
            filename,
            doc_type,
            len(lines),
            len(text),
        )

        start_idx, start_reason = find_smart_damage_block_start(lines)
        slice_start = start_idx
        if start_reason == "no_table_marker":
            if len(lines) > 16:
                slice_start = min(max(14, len(lines) // 6), len(lines))
            else:
                # короткий документ: не разбирать с первых строк (шапка)
                slice_start = min(3, len(lines))

        prev_center = min(max(0, slice_start), max(0, len(lines) - 1))
        preview = _preview_lines_window(lines, prev_center) if lines else ""
        logger.info(
            "[damage_extract] Старт блока: raw_line_index=%s slice_line_index=%s reason=%s preview=%s",
            start_idx,
            slice_start,
            start_reason,
            preview,
        )

        slice_lines = lines[slice_start:]
        rows = _build_rows_from_lines(slice_lines, source_filename=filename)
        rows = _merge_consecutive_duplicates(rows)
        doc_mode = "table" if rows else "none"
        diag = _collect_document_line_diagnostics(lines, text)

        if rows:
            had_table_rows = True
            logger.info(
                "[damage_extract] Режим table: document_id=%s rows=%s "
                "(raw_start=%s slice_start=%s reason=%s; diag: part_lines=%s damage_kw_lines=%s)",
                doc_id,
                len(rows),
                start_idx,
                slice_start,
                start_reason,
                diag["lines_with_part"],
                diag["lines_with_damage_kw"],
            )
        else:
            logger.info(
                "[damage_extract] table: 0 строк document_id=%s | raw_start=%s slice=%s reason=%s | preview=%s",
                doc_id,
                start_idx,
                slice_start,
                start_reason,
                _preview_lines_window(lines, min(slice_start, max(0, len(lines) - 1)), 2, 200),
            )
            fb_rows, fb_reason = extract_damages_fallback_text(text, source_filename=filename)
            fb_rows = _merge_consecutive_duplicates(fb_rows)
            if fb_rows:
                rows = fb_rows
                doc_mode = "fallback_text"
                had_fallback_rows = True
                logger.info(
                    "[damage_extract] Режим fallback_text: document_id=%s rows=%s; "
                    "table_failed raw_start=%s slice_start=%s reason=%s; detail=%s",
                    doc_id,
                    len(rows),
                    start_idx,
                    slice_start,
                    start_reason,
                    fb_reason,
                )
            else:
                nar_rows, nar_reason, nar_stats = extract_damages_from_narrative_text(
                    text, source_filename=filename
                )
                nar_rows = _merge_consecutive_duplicates(nar_rows)
                if nar_rows:
                    rows = nar_rows
                    doc_mode = "narrative_text"
                    had_narrative_rows = True
                    logger.info(
                        "[damage_extract] Режим narrative_text: document_id=%s rows=%s; "
                        "table/fallback пусты; narrative_stats=%s; detail=%s",
                        doc_id,
                        len(rows),
                        nar_stats,
                        nar_reason,
                    )
                else:
                    logger.warning(
                        "[damage_extract] Нуль строк после table+fallback+narrative: document_id=%s "
                        "filename=%s | raw_start=%s slice_start=%s reason=%s | "
                        "diag part_lines=%s damage_kw_lines=%s | fallback=%s | narrative=%s",
                        doc_id,
                        filename,
                        start_idx,
                        slice_start,
                        start_reason,
                        diag["lines_with_part"],
                        diag["lines_with_damage_kw"],
                        fb_reason,
                        nar_reason,
                    )
                    warnings.append(
                        f"No damage rows from document {filename} (document_id={doc_id}): "
                        f"raw_start={start_idx}, slice_start={slice_start}, reason={start_reason}; "
                        f"lines_with_part={diag['lines_with_part']}, "
                        f"lines_with_damage_kw={diag['lines_with_damage_kw']}, "
                        f"text_has_damage_kw={diag['text_has_damage_kw']}; "
                        f"fallback={fb_reason}; narrative={nar_reason}"
                    )

        all_rows.extend(rows)

    all_rows = normalize_damage_rows(all_rows)
    all_rows = _assign_row_numbers(all_rows)

    if had_table_rows:
        extraction_mode = "table"
    elif had_fallback_rows:
        extraction_mode = "fallback_text"
    elif had_narrative_rows:
        extraction_mode = "narrative_text"
    else:
        extraction_mode = "none"

    logger.info(
        "Всего извлечено повреждений: %s (extraction_mode=%s)",
        len(all_rows),
        extraction_mode,
    )

    return {
        "rows": all_rows,
        "summary": {"count": len(all_rows), "extraction_mode": extraction_mode},
        "warnings": warnings,
    }


def needs_zero_damage_emphasis(result_json: dict[str, Any]) -> bool:
    """Есть ли основания ожидать ненулевую таблицу повреждений (источники/типы документов)."""
    routing = result_json.get("analysis_routing") or {}
    if routing.get("damage_sources"):
        return True
    for d in (result_json.get("document_classification") or {}).get("documents") or []:
        if (d.get("doc_type") or "") in ("inspection_report", "expert_report", "calculation"):
            return True
    return False


def append_zero_damage_pipeline_warnings(result_json: dict[str, Any]) -> None:
    """
    Если таблица пуста, но в деле есть damage_sources / экспертные документы —
    добавляет явное предупреждение в damage_table.warnings.
    """
    dt = result_json.get("damage_table")
    if not isinstance(dt, dict):
        return
    count = (dt.get("summary") or {}).get("count", 0)
    if count > 0:
        return
    if not needs_zero_damage_emphasis(result_json):
        return
    msg = (
        "Повреждения не извлечены из текстов при наличии damage_sources и/или документов "
        "заключения, акта осмотра или калькуляции. Вероятные причины: неверный якорь начала таблицы, "
        "недостаточный разбор narrative-текста, сбой OCR (Poppler/Tesseract) или нестандартные "
        "наименования деталей. См. логи [damage_extract] и предупреждения text_extraction."
    )
    warns = list(dt.get("warnings") or [])
    if msg not in warns:
        warns.append(msg)
    dt["warnings"] = warns
