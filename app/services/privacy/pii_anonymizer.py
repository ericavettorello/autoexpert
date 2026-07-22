"""Локальное обезличивание текста и имён файлов перед внешним ИИ."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.core.logger import get_logger
from app.services.privacy.pii_crypto import value_hash
from app.services.privacy.pii_mapping_store import PiiMappingStore

logger = get_logger(__name__)

PLACEHOLDER_RE = re.compile(r"\*\*\*[A-ZА-ЯЁ0-9_]+\*\*\*", re.IGNORECASE)

# --- Паттерны PII (порядок важен: сначала более специфичные) ---
_RE_EMAIL = re.compile(
    r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"
)
_RE_PHONE = re.compile(
    r"(?<!\d)(?:\+7|8)[\s\-]?(?:\(?\d{3}\)?[\s\-]?)?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}(?!\d)"
)
_RE_SNILS = re.compile(r"\b\d{3}[-\s]?\d{3}[-\s]?\d{3}[-\s]?\d{2}\b")
_RE_INN_FL = re.compile(r"\b\d{12}\b")
_RE_PASSPORT = re.compile(
    r"(?i)(?:паспорт(?:ные\s+данные)?|серия\s+и\s+номер)[:\s]*"
    r"(\d{2}\s?\d{2}\s?\d{6}|\d{4}\s?\d{6})"
    r"|"
    r"\b(\d{2}\s\d{2}\s\d{6})\b"
)
_RE_VIN = re.compile(r"\b([A-HJ-NPR-Z0-9]{17})\b", re.IGNORECASE)
_RE_PLATE = re.compile(
    r"(?i)(?<![A-ZА-ЯЁ0-9])"
    r"([АВЕКМНОРСТУХABEKMHOPCTYX]\s?\d{3}\s?[АВЕКМНОРСТУХABEKMHOPCTYX]{2}\s?\d{2,3})"
    r"(?![A-ZА-ЯЁ0-9])"
)
_RE_BANK = re.compile(
    r"(?i)(?:р/?с|расч[её]тный\s+сч[её]т|корr?\.?\s*сч[её]т|к/?с|бик)[:\s]*"
    r"(\d{9,20})"
    r"|"
    r"\b(\d{20})\b"
)
_RE_POLICY = re.compile(
    r"(?i)(?:полис(?:у|а|е)?|серия\s+полиса)[:\s№#]*([A-ZА-ЯЁ0-9\-/]{6,32})"
)
_RE_CASE_NUM = re.compile(
    r"(?i)(?:номер\s+дела|дело\s*№|страховое\s+дело)[:\s№#]*([A-ZА-ЯЁ0-9\-/]{4,40})"
)
_RE_CLAIM = re.compile(
    r"(?i)(?:заявлени[еяю]|номер\s+заявлени)[:\s№#]*([A-ZА-ЯЁ0-9\-/]{4,40})"
)
_RE_DOC_NUM = re.compile(
    r"(?i)(?:экспертн(?:ое|ого)\s+заключени[ея]|№\s*заключени|ПТС|СТС|св-во)[:\s№#]*"
    r"([A-ZА-ЯЁ0-9\-/]{4,40})"
)
_RE_DOB = re.compile(
    r"(?i)(?:дата\s+рождения|рожден[ия])[:\s]*"
    r"(\d{2}[.\-/]\d{2}[.\-/]\d{4})"
)
_RE_ADDRESS = re.compile(
    r"(?i)(?:адрес(?:\s+регистрации|\s+проживания|\s+страхователя|\s+потерпевшего)?|"
    r"проживающ(?:ий|ая|ее)\s+по\s+адресу)\s*:\s*"
    r"([^\n]{5,200})"
)
_RE_ADDRESS_INLINE = re.compile(
    r"(?i)\b(г\.\s*[А-ЯЁ][а-яё\-]+,\s*ул\.\s*[А-ЯЁа-яё\-\s\d.,/№]{3,80})"
)
# ФИО: 2–3 слова с заглавной (кириллица), не из allowlist деталей
_RE_FIO = re.compile(
    r"(?<![А-ЯЁа-яё])"
    r"([А-ЯЁ][а-яё]{1,30}(?:\s+[А-ЯЁ][а-яё]{1,30}){1,2})"
    r"(?![А-ЯЁа-яё])"
)
_RE_INITIALS = re.compile(
    r"(?<![А-ЯЁа-яё])([А-ЯЁ]\.\s*[А-ЯЁ]\.\s*[А-ЯЁ][а-яё]{1,30}|[А-ЯЁ][а-яё]{1,30}\s+[А-ЯЁ]\.\s*[А-ЯЁ]\.)(?![А-ЯЁа-яё])"
)
_RE_INSURER = re.compile(
    r"(?i)((?:ПАО|АО|ООО|САО|СПАО)\s+[«\"]?[А-ЯЁA-Z][^«»\"\n,]{2,60}[»\"]?"
    r"|страховая\s+компания\s+[«\"]?[А-ЯЁA-Z][^«»\"\n,]{2,40}[»\"]?)"
)

# Технические термины — не маскировать как ФИО
_TECH_ALLOWLIST = frozenset(
    {
        "переднее",
        "передняя",
        "передний",
        "заднее",
        "задняя",
        "задний",
        "левое",
        "левая",
        "левый",
        "правое",
        "правая",
        "правый",
        "бампер",
        "крыло",
        "капот",
        "дверь",
        "фара",
        "фонарь",
        "стекло",
        "зеркало",
        "порог",
        "стойка",
        "крыша",
        "багажник",
        "радиатор",
        "решетка",
        "панель",
        "усилитель",
        "лонжерон",
        "диск",
        "шина",
        "колесо",
        "toyota",
        "hyundai",
        "kia",
        "lada",
        "volkswagen",
        "bmw",
        "mercedes",
        "audi",
        "skoda",
        "renault",
        "nissan",
        "mazda",
        "ford",
        "chevrolet",
        "деформация",
        "повреждение",
        "царапина",
        "вмятина",
        "трещина",
        "разрыв",
        "скол",
        "коррозия",
    }
)

_ROLE_INSURED = re.compile(r"(?i)страхов(?:атель|ателя|ателю)")
_ROLE_VICTIM = re.compile(r"(?i)потерпевш")

# Простые русские падежные окончания для ФИО (эвристика)
_CASE_ENDINGS: list[tuple[str, str]] = [
    ("ого", "РОД"),
    ("ему", "ДАТ"),
    ("ому", "ДАТ"),
    ("ым", "ТВОР"),
    ("ом", "ТВОР"),
    ("е", "ПРЕД"),
    ("а", "РОД"),
    ("у", "ДАТ"),
    ("ой", "ТВОР"),
    ("ым", "ТВОР"),
]


def _is_tech_phrase(text: str) -> bool:
    words = re.findall(r"[А-ЯЁа-яёA-Za-z]+", text.lower())
    if not words:
        return True
    return all(w in _TECH_ALLOWLIST for w in words) or any(
        w in _TECH_ALLOWLIST for w in words if len(words) <= 3 and w in _TECH_ALLOWLIST
    )


def _guess_case_suffix(surface: str, nominative_guess: str) -> str | None:
    if surface == nominative_guess:
        return None
    s = surface.lower()
    for ending, suffix in _CASE_ENDINGS:
        if s.endswith(ending) and len(s) > len(ending) + 2:
            return suffix
    return "ВИН" if s != nominative_guess.lower() else None


def _replace_span(
    text: str,
    start: int,
    end: int,
    placeholder: str,
) -> str:
    return text[:start] + placeholder + text[end:]


def _collect_matches(pattern: re.Pattern[str], text: str, group: int = 0) -> list[tuple[int, int, str]]:
    out: list[tuple[int, int, str]] = []
    for m in pattern.finditer(text):
        if group and m.lastindex and m.lastindex >= group:
            g = m.group(group)
            if not g:
                # try other groups
                for i in range(1, (m.lastindex or 0) + 1):
                    if m.group(i):
                        out.append((m.start(i), m.end(i), m.group(i)))
                        break
                continue
            out.append((m.start(group), m.end(group), g))
        else:
            out.append((m.start(), m.end(), m.group(0)))
    return out


def anonymize_text(
    case_id: int,
    text: str,
    store: PiiMappingStore,
) -> tuple[str, int]:
    """
    Заменить PII на уникальные метки. Возвращает (текст, число_новых_замен_в_этом_вызове).
    Одна сущность в рамках дела → одна метка.
    """
    if not text:
        return text, 0

    # Не трогать уже существующие плейсхолдеры
    protected: list[str] = []

    def _protect(m: re.Match[str]) -> str:
        protected.append(m.group(0))
        return f"\x00PH{len(protected) - 1}\x00"

    work = PLACEHOLDER_RE.sub(_protect, text)
    replacements = 0

    def _mask(entity_type: str, value: str, *, case_suffix: str | None = None, base_vh: str | None = None) -> str:
        nonlocal replacements
        ph = store.get_or_create_placeholder(
            case_id,
            entity_type,
            value,
            case_suffix=case_suffix,
            base_value_hash=base_vh,
        )
        replacements += 1
        return ph

    # 1) Email
    for start, end, val in reversed(_collect_matches(_RE_EMAIL, work)):
        work = _replace_span(work, start, end, _mask("EMAIL", val))

    # 2) Phone
    for start, end, val in reversed(_collect_matches(_RE_PHONE, work)):
        work = _replace_span(work, start, end, _mask("ТЕЛЕФОН", val))

    # 3) SNILS / INN / passport / VIN / plate / bank
    for start, end, val in reversed(_collect_matches(_RE_SNILS, work)):
        digits = re.sub(r"\D", "", val)
        if len(digits) == 11:
            work = _replace_span(work, start, end, _mask("СНИЛС", val))

    for start, end, val in reversed(_collect_matches(_RE_PASSPORT, work)):
        work = _replace_span(work, start, end, _mask("ПАСПОРТ", val.strip()))

    for start, end, val in reversed(_collect_matches(_RE_VIN, work)):
        if re.search(r"[A-Za-z]", val) and re.search(r"\d", val):
            work = _replace_span(work, start, end, _mask("VIN", val.upper()))

    for start, end, val in reversed(_collect_matches(_RE_PLATE, work)):
        work = _replace_span(work, start, end, _mask("ГОСНОМЕР", val.upper()))

    for start, end, val in reversed(_collect_matches(_RE_BANK, work)):
        work = _replace_span(work, start, end, _mask("БАНКОВСКИЕ_РЕКВИЗИТЫ", val.strip()))

    for start, end, val in reversed(_collect_matches(_RE_INN_FL, work)):
        # skip if already inside placeholder markers nearby
        work = _replace_span(work, start, end, _mask("ИНН", val))

    for start, end, val in reversed(_collect_matches(_RE_DOB, work)):
        work = _replace_span(work, start, end, _mask("ДАТА_РОЖДЕНИЯ", val.strip()))

    for start, end, val in reversed(_collect_matches(_RE_POLICY, work)):
        work = _replace_span(work, start, end, _mask("НОМЕР_ПОЛИСА", val.strip()))

    for start, end, val in reversed(_collect_matches(_RE_CASE_NUM, work)):
        work = _replace_span(work, start, end, _mask("НОМЕР_ДЕЛА", val.strip()))

    for start, end, val in reversed(_collect_matches(_RE_CLAIM, work)):
        work = _replace_span(work, start, end, _mask("НОМЕР_ЗАЯВЛЕНИЯ", val.strip()))

    for start, end, val in reversed(_collect_matches(_RE_DOC_NUM, work)):
        work = _replace_span(work, start, end, _mask("НОМЕР_ДОКУМЕНТА", val.strip()))

    for start, end, val in reversed(_collect_matches(_RE_ADDRESS, work, group=1)):
        cleaned = val.strip(" :,—-")
        if len(cleaned) >= 5:
            work = _replace_span(work, start, end, _mask("АДРЕС", cleaned))

    for start, end, val in reversed(_collect_matches(_RE_ADDRESS_INLINE, work, group=1)):
        cleaned = val.strip(" :,—-")
        if len(cleaned) >= 8:
            work = _replace_span(work, start, end, _mask("АДРЕС", cleaned))

    for start, end, val in reversed(_collect_matches(_RE_INSURER, work)):
        work = _replace_span(work, start, end, _mask("СТРАХОВЩИК", val.strip()))

    # Initials then FIO
    for start, end, val in reversed(_collect_matches(_RE_INITIALS, work)):
        work = _replace_span(work, start, end, _mask("ФИО", val.strip()))

    fio_matches = list(_RE_FIO.finditer(work))
    for m in reversed(fio_matches):
        val = m.group(1).strip()
        if _is_tech_phrase(val):
            continue
        # Role-specific entity types
        window = work[max(0, m.start() - 40) : m.end() + 40]
        entity = "ФИО"
        if _ROLE_INSURED.search(window):
            entity = "СТРАХОВАТЕЛЬ"
        elif _ROLE_VICTIM.search(window):
            entity = "ПОТЕРПЕВШИЙ"

        words = val.split()
        # Nominative base hash = value_hash of as-is for first occurrence
        base_vh = value_hash(val, entity_type=entity)
        # If looks declined (last word ends with case ending vs typical -ов/-ин/-ий)
        suffix = None
        last = words[-1]
        if last.lower().endswith(("ого", "ому", "ым", "ой", "еву", "евой")):
            # Register under nominative-ish stem for family grouping
            stem = re.sub(r"(ого|ому|ым|ой|еву|евой)$", "", last, flags=re.I)
            if stem:
                nom_guess = " ".join(words[:-1] + [stem]) if len(words) > 1 else stem
                base_vh = value_hash(nom_guess, entity_type=entity)
                suffix = _guess_case_suffix(val, nom_guess)

        work = _replace_span(
            work,
            m.start(1),
            m.end(1),
            _mask(entity, val, case_suffix=suffix, base_vh=base_vh),
        )

    # Restore protected placeholders
    for i, ph in enumerate(protected):
        work = work.replace(f"\x00PH{i}\x00", ph)

    logger.info(
        "[case_id=%s] anonymize_text: replacements=%s entities_in_store=%s",
        case_id,
        replacements,
        store.count_entities(case_id),
    )
    return work, replacements


def restore_text(case_id: int, text: str, store: PiiMappingStore) -> str:
    """Вернуть исходные значения вместо ***МЕТОК***."""
    if not text:
        return text
    mapping = store.get_restore_map(case_id)
    if not mapping:
        return text
    # Длинные плейсхолдеры сначала
    out = text
    for ph in sorted(mapping.keys(), key=len, reverse=True):
        out = out.replace(ph, mapping[ph])
    return out


def anonymize_filename(case_id: int, filename: str, store: PiiMappingStore) -> str:
    """Обезличить PII в имени файла, сохранив расширение."""
    if not filename:
        return filename
    path = Path(filename)
    stem = path.stem
    suffix = path.suffix
    # Подчёркивания/дефисы → пробелы для детекции ФИО, затем сборка
    stem_spaced = re.sub(r"[_\-]+", " ", stem)
    anon_spaced, _ = anonymize_text(case_id, stem_spaced, store)
    # Вернуть разделители-подчёркивания между токенами, если исходник был с _
    if "_" in stem and " " not in stem:
        anon_stem = re.sub(r"\s+", "_", anon_spaced.strip())
    else:
        anon_stem = anon_spaced
    return f"{anon_stem}{suffix}"


def anonymize_obj(case_id: int, obj: Any, store: PiiMappingStore) -> Any:
    """Рекурсивно обезличить строки в dict/list (для JSON payload)."""
    if isinstance(obj, str):
        text, _ = anonymize_text(case_id, obj, store)
        return text
    if isinstance(obj, list):
        return [anonymize_obj(case_id, x, store) for x in obj]
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            if k in ("filename", "source_filename", "label", "archive_member_name") and isinstance(v, str):
                out[k] = anonymize_filename(case_id, v, store)
            else:
                out[k] = anonymize_obj(case_id, v, store)
        return out
    return obj


def restore_obj(case_id: int, obj: Any, store: PiiMappingStore) -> Any:
    if isinstance(obj, str):
        return restore_text(case_id, obj, store)
    if isinstance(obj, list):
        return [restore_obj(case_id, x, store) for x in obj]
    if isinstance(obj, dict):
        return {k: restore_obj(case_id, v, store) for k, v in obj.items()}
    return obj
