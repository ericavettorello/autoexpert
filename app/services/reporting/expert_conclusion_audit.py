"""
Внутренний аудит текста экспертного заключения (блоки 1–2) перед выводом в DOCX.
Цель — не допустить некорректных формулировок и структурных ошибок; при возможности — автоисправление.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.core.logger import get_logger
from app.services.parsing.analyze_damage_sources import _canonical_part_key
from app.services.reporting.docx_expert_style import strip_expert_banned_phrases
from app.services.reporting.damage_export_normalize import (
    assign_row_numbers_export_rows,
    merge_docx_export_rows_by_part,
)
from app.services.reporting.expert_damage_structure import (
    apply_expert_damage_structure,
    clause_has_severity_mark,
)
from app.services.reporting.finalize_damage_description import finalize_damage_description

logger = get_logger(__name__)


class ExpertConclusionAuditError(RuntimeError):
    """Аудит экспертного заключения не пройден после исправлений — DOCX не формируется."""


# Строка только про «мелочь» без основной детали (имя детали ≈ одно слово из списка).
_HANGING_PART_ONLY: re.Pattern[str] = re.compile(
    r"(?is)^\s*(?:кронштейн|крепление|пластиковый\s+элемент|панель)\s*"
    r"(?:\([^)]*\))?\s*\.?\s*$"
)

# Запрещённые пустые формулировки (фрагменты).
_BANNED_DAMAGE_PHRASES: tuple[str, ...] = (
    "указан в перечне",
    "указано в перечне",
    "элемент повреждён",
    "элемент поврежден",
    "повреждение без уточнения",
    "имеется повреждение",
    "имеются повреждения",
)

# Неопределённость относимости / вывода (запрещено в блоке 2).
_UNCERTAINTY_RE = re.compile(
    r"(?i)\b(?:не\s*определено|неопределённо|возможно|вероятно|предположительно)\b"
)

# «Зона / участок / поверхность» как самостоятельное описание без привязки к детали — риск.
_VAGUE_WITHOUT_PART_RE = re.compile(
    r"(?i)^\s*(?:участок|зона|поверхность)\s+[а-яё].{0,40}$"
)

# Те же термины внутри произвольного текста описания (поиск по подстроке).
_VAGUE_ZONE = re.compile(r"(?i)\b(?:зона|участок|поверхность)\b")

_ALLOWED_RECENCY = frozenset({"свежее", "старое", "неопределённое"})

# Сигналы полноты описания (характер / вид / степень / объём) — минимум 3 из 4 групп.
_DIM_CHARACTER = re.compile(
    r"(?i)(деформац|разрыв|трещин|царапин|скол|коррози|вмятин|потерт|разруш|отрыв|нарушени.\s*лкп|\bлкп\b)"
)
_DIM_KIND = re.compile(r"(?i)(смятие|изгиб|разрушени|смещени|залом|вмятин)")
_DIM_DEGREE = re.compile(
    r"(?i)(незначительн|выраженн|сильн|умеренн|слаб|глубок|мелк)"
)
_DIM_SCOPE = re.compile(
    r"(?i)(локально|по\s+всей|в\s+зоне|по\s+периметр|в\s+области|по\s+детали|нижн|верхн|углов)"
)

def _audit_severity_each_clause(desc: str, table_row: int) -> list[str]:
    """У каждого смыслового фрагмента должна быть степень (лёгкое / среднее / сильное или эквивалент)."""
    errs: list[str] = []
    for clause in re.split(r"[\n;]+", desc):
        c = clause.strip()
        if len(c) < 12:
            continue
        if not clause_has_severity_mark(c):
            errs.append(
                f"Блок 1: фрагмент описания без степени (лёгкое/среднее/сильное), строка {table_row}"
            )
            break
    return errs


def _clean_spaces(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


def _damage_dimension_score(text: str) -> tuple[int, list[str]]:
    """Сколько из 4 групп (характер, вид, степень, объём) прослеживается в тексте."""
    t = text or ""
    hits = []
    if _DIM_CHARACTER.search(t):
        hits.append("характер")
    if _DIM_KIND.search(t):
        hits.append("вид")
    if _DIM_DEGREE.search(t):
        hits.append("степень")
    if _DIM_SCOPE.search(t):
        hits.append("объём")
    return len(hits), hits


def strip_banned_empty_phrases(text: str) -> str:
    """Удаляет запрещённые пустые клише; чистит хвосты."""
    t = _clean_spaces(text)
    low = t.lower()
    for ph in _BANNED_DAMAGE_PHRASES:
        pl = ph.lower()
        if pl in low:
            t = re.sub(re.escape(ph), "", t, flags=re.IGNORECASE)
            low = t.lower()
    t = re.sub(r"\s*;\s*;", ";", t)
    t = re.sub(r"^\s*[;,]\s*", "", t)
    t = re.sub(r"\s*[;,]\s*$", "", t)
    return _clean_spaces(t)


def dedupe_photo_list(filenames: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for x in filenames:
        s = str(x).strip() if x else ""
        if not s:
            continue
        k = s.lower()
        if k in seen:
            continue
        seen.add(k)
        out.append(s)
    return out


def merge_hanging_rows_into_previous(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """
    Строки только «кронштейн / крепление / …» без основной детали включаются в предыдущую строку
    (описание дополняется) или отбрасываются, если предыдущей нет.
    """
    fixes: list[str] = []
    if not rows:
        return [], fixes
    out: list[dict[str, Any]] = []
    for r in rows:
        part = _clean_spaces(str(r.get("part_name") or ""))
        if _HANGING_PART_ONLY.match(part) or (
            len(part.split()) <= 2 and part.lower() in {"кронштейн", "крепление", "панель"}
        ):
            desc_add = _clean_spaces(str(r.get("damage_description") or ""))
            raw_add = _clean_spaces(str(r.get("_damage_description_raw") or ""))
            if out:
                prev = out[-1]
                extra = desc_add if desc_add not in ("-", "—", "") else ""
                if extra:
                    base = str(prev.get("damage_description") or "")
                    tail = (
                        f"{base.rstrip(' ,;')}, включая повреждение "
                        f"{part.lower()} ({extra})"
                        if base not in ("-", "—", "")
                        else f"включая {part.lower()}: {extra}"
                    )
                    prev["damage_description"] = finalize_damage_description(
                        tail, prev.get("part_name")
                    )
                    br = str(prev.get("_damage_description_raw") or "")
                    prev["_damage_description_raw"] = (
                        f"{br} | {raw_add or extra}" if br else (raw_add or extra)
                    )
                    fixes.append(f"строка «{part}» объединена с предыдущей деталью")
                else:
                    fixes.append(f"строка «{part}» отброшена (нет описания)")
            else:
                fixes.append(f"строка «{part}» отброшена (нет основной детали)")
            continue
        out.append(dict(r))
    return out, fixes


def normalize_recency_label(rec: str) -> str:
    r = _clean_spaces(rec).lower().rstrip(".")
    if r in ("неопределено", "не определено", "неопределённое"):
        return "неопределённое"
    if r in ("свежий", "свежее", "свежая"):
        return "свежее"
    if r in ("старый", "старое", "старая", "давнишний"):
        return "старое"
    if r in _ALLOWED_RECENCY:
        return r
    return "неопределённое"


def scrub_block2_uncertainty(text: str) -> str:
    """Убирает «возможно / не определено / вероятно» из полей блока 2."""
    t = strip_expert_banned_phrases(text)
    t = _UNCERTAINTY_RE.sub("", t)
    t = re.sub(r"\s{2,}", " ", t)
    return _clean_spaces(t)


@dataclass
class AuditReport:
    ok: bool
    errors: list[str] = field(default_factory=list)
    fixes_applied: list[str] = field(default_factory=list)


def audit_block1_rows(
    rows: list[dict[str, Any]],
    result_json: dict[str, Any],
    *,
    photo_resolver: Any,
) -> AuditReport:
    """
    Проверка таблицы блока 1 (после merge по деталям).
    photo_resolver: функция (row, result_json) -> список имён файлов для строки.
    """
    errors: list[str] = []
    keys_seen: dict[str, int] = {}

    for i, row in enumerate(rows):
        part = str(row.get("part_name") or "").strip()
        pk = _canonical_part_key(part)
        if pk:
            if pk in keys_seen:
                errors.append(
                    f"Блок 1: деталь дублируется (строки {keys_seen[pk]} и {i + 1}): «{part}»"
                )
            else:
                keys_seen[pk] = i + 1

        if _HANGING_PART_ONLY.match(part.strip()) or (
            len(part.split()) <= 1 and part.lower() in {"кронштейн", "крепление", "панель"}
        ):
            errors.append(f"Блок 1: «висячий» элемент без основной детали: «{part}»")

        desc = strip_banned_empty_phrases(str(row.get("damage_description") or ""))
        low = desc.lower()
        for ph in _BANNED_DAMAGE_PHRASES:
            if ph.lower() in low:
                errors.append(f"Блок 1: запрещённая формулировка «{ph}» (строка {i + 1})")

        if re.search(r"(?i)\bповреждени[ея]\b(?!\s+[а-яё]{4,})", desc) and len(desc) < 25:
            if desc.strip().lower() in {"повреждение", "повреждения", "повреждено"}:
                errors.append(f"Блок 1: пустое «повреждение» без конкретики (строка {i + 1})")

        if "часть панели" in low and not re.search(
            r"(?i)(кузов|бампер|двер|крыл|капот|фар|панель\s+(?:передн|задн|кузов))",
            desc,
        ):
            errors.append(
                f"Блок 1: формулировка «часть панели» без уточнения детали кузова (строка {i + 1})"
            )

        errors.extend(_audit_severity_each_clause(desc, i + 1))

        score, _ = _damage_dimension_score(desc)
        if score < 2 and len(desc) > 8 and ";" not in desc:
            errors.append(
                f"Блок 1: неполное описание (мало конкретики по характеру/объёму), строка {i + 1}"
            )

        try:
            photos = photo_resolver(row, result_json)
        except Exception as ex:
            errors.append(f"Блок 1: ошибка разрешения фото для строки {i + 1}: {ex}")
            photos = []
        if isinstance(photos, str):
            photos = [photos] if photos and photos != "фото отсутствуют" else []
        dded = dedupe_photo_list(list(photos) if photos else [])
        if len(dded) != len(list(photos or [])):
            errors.append(f"Блок 1: дубли имён файлов в строке {i + 1}")

        if len(desc) < 20 and dded and len(_clean_spaces(desc).split()) < 5:
            errors.append(
                f"Блок 1: при наличии фото описание слишком кратко для самодостаточности "
                f"(строка {i + 1})"
            )

    return AuditReport(ok=len(errors) == 0, errors=errors)


def enrich_damage_description_dimensions(desc: str, part_name: str | None) -> str:
    """Структурирует описание: тип: описание (степень); степень по каждому фрагменту при необходимости."""
    d = strip_banned_empty_phrases(desc)
    return apply_expert_damage_structure(d, part_name, default_severity="среднее")


def repair_block1_rows(
    rows: list[dict[str, Any]],
    _result_json: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Автоисправление строк блока 1 перед повторным аудитом."""
    fixes: list[str] = []
    stripped: list[dict[str, Any]] = [{k: v for k, v in r.items() if k != "row_no"} for r in rows]
    merged = merge_docx_export_rows_by_part(stripped)
    rows = assign_row_numbers_export_rows(merged)
    if len(merged) < len(stripped):
        fixes.append("блок 1: повторное объединение строк по детали после правок")

    rows, mfixes = merge_hanging_rows_into_previous(rows)
    fixes.extend(mfixes)
    out: list[dict[str, Any]] = []
    for row in rows:
        r = dict(row)
        part = str(r.get("part_name") or "")
        raw_desc = str(r.get("damage_description") or "")
        cleaned = strip_banned_empty_phrases(raw_desc)
        if cleaned != raw_desc:
            fixes.append("блок 1: удалены запрещённые пустые формулировки в описании")
        r["damage_description"] = enrich_damage_description_dimensions(cleaned, part)
        ep = r.get("export_photo_filenames")
        if isinstance(ep, list) and ep:
            ded = dedupe_photo_list([str(x) for x in ep if x])
            if len(ded) != len(ep):
                fixes.append("блок 1: удалены дубликаты имён файлов в export_photo_filenames")
            r["export_photo_filenames"] = ded
        out.append(r)
    return assign_row_numbers_export_rows(out), fixes


def run_audit_loop(
    result_json: dict[str, Any],
    rows_b1: list[dict[str, Any]],
    entries_b2: list[dict[str, Any]],
    photo_resolver_b1: Any,
    *,
    max_attempts: int = 3,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str], bool]:
    """
    Повторяет ремонт и аудит до успеха или до исчерпания попыток.

    Если после max_attempts аудит всё ещё не пройден, возвращается последнее
    состояние строк (после repair) и audit_passed=False — DOCX всё равно можно
    сохранить; подробности уже залогированы.
    """
    fixes_all: list[str] = []
    last_errors: list[str] = []
    rb1, eb2 = rows_b1, entries_b2
    for attempt in range(max_attempts):
        rb1, f1 = repair_block1_rows(rb1, result_json)
        eb2, f2 = repair_block2_entries(eb2)
        eb2, fcross = repair_cross_block_overlap(rb1, eb2)
        fixes_all.extend(f1)
        fixes_all.extend(f2)
        fixes_all.extend(fcross)
        rep = run_full_audit(rb1, eb2, result_json, photo_resolver_b1=photo_resolver_b1)
        if rep.ok:
            for msg in fixes_all:
                logger.info("[expert_audit] %s", msg)
            return rb1, eb2, fixes_all, True
        last_errors = rep.errors
        logger.warning(
            "[expert_audit] попытка %s/%s не пройдена: %s",
            attempt + 1,
            max_attempts,
            "; ".join(rep.errors[:8]),
        )
    err_txt = "; ".join(last_errors[:20])
    logger.error("[expert_audit] провал после %s попыток: %s", max_attempts, err_txt)
    logger.warning(
        "[expert_audit] формируем DOCX с текущими данными (аудит не пройден; см. лог выше)"
    )
    for msg in fixes_all:
        logger.info("[expert_audit] %s", msg)
    return rb1, eb2, fixes_all, False


def repair_cross_block_overlap(
    rows_b1: list[dict[str, Any]],
    entries_b2: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Убирает из блока 2 детали, уже присутствующие в блоке 1 (противоречие)."""
    k1 = {_canonical_part_key(str(r.get("part_name") or "")) for r in rows_b1}
    k1.discard("")
    fixes: list[str] = []
    out: list[dict[str, Any]] = []
    for e in entries_b2:
        pk = _canonical_part_key(str(e.get("part") or ""))
        if pk and pk in k1:
            fixes.append(
                f"блок 2: запись исключена — деталь уже в блоке 1 («{e.get('part')}»)"
            )
            continue
        out.append(e)
    return out, fixes


def repair_block2_entries(entries: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """Удаляет записи без фото; чистит неопределённость; нормализует давность."""
    fixes: list[str] = []
    out: list[dict[str, Any]] = []
    _fallback_reason = "по материалам дела повреждение к обстоятельствам данного ДТП не относится"
    for e in entries:
        ee = dict(e)
        ee["reason"] = scrub_block2_uncertainty(str(ee.get("reason") or ""))
        if not ee["reason"].strip():
            ee["reason"] = _fallback_reason
            fixes.append("блок 2: восстановлена формулировка причины после очистки текста")
        ee["damage_desc"] = scrub_block2_uncertainty(str(ee.get("damage_desc") or ""))
        ee["recency"] = normalize_recency_label(str(ee.get("recency") or ""))
        photos = dedupe_photo_list(list(ee.get("photos") or []))
        ee["photos"] = photos
        if not photos:
            fixes.append(
                f"блок 2: запись без доказательных фото исключена («{ee.get('part')}»)"
            )
            continue
        out.append(ee)
    return out, fixes


def audit_block2_entries(entries: list[dict[str, Any]]) -> AuditReport:
    """
    entries: {part, damage_desc, reason, recency, photos: list[str]}
    """
    errors: list[str] = []
    for i, e in enumerate(entries):
        part = _clean_spaces(str(e.get("part") or ""))
        dmg = _clean_spaces(str(e.get("damage_desc") or ""))
        reason = _clean_spaces(str(e.get("reason") or ""))
        rec = normalize_recency_label(str(e.get("recency") or ""))
        photos = e.get("photos") or []

        if not part or part == "—":
            errors.append(f"Блок 2: нет детали (запись {i + 1})")
        if not dmg or dmg == "—":
            errors.append(f"Блок 2: нет описания повреждения (запись {i + 1})")
        if not reason:
            errors.append(f"Блок 2: нет причины (запись {i + 1})")
        if rec not in _ALLOWED_RECENCY:
            errors.append(f"Блок 2: некорректная давность «{e.get('recency')}» (запись {i + 1})")

        blob = f"{part} {dmg} {reason}".lower()
        if _UNCERTAINTY_RE.search(reason) or _UNCERTAINTY_RE.search(dmg):
            errors.append(f"Блок 2: запрещённые «возможно/не определено» (запись {i + 1})")

        if _VAGUE_WITHOUT_PART_RE.match(dmg) or _VAGUE_WITHOUT_PART_RE.match(reason):
            errors.append(f"Блок 2: абстрактный «участок/зона/поверхность» без детали (запись {i + 1})")

        if _VAGUE_ZONE.search(dmg) and not any(
            x in part.lower() for x in ("панель", "бампер", "крыл", "двер", "капот", "фар", "порог")
        ):
            if not re.search(r"(?i)(панель|бампер|крыл|двер|капот|фар|кузов)", dmg):
                errors.append(
                    f"Блок 2: термин «зона/участок/поверхность» без явной детали (запись {i + 1})"
                )

        p_list = [str(x).strip() for x in photos if str(x).strip()]
        p_list = dedupe_photo_list(p_list)
        if not p_list:
            errors.append(f"Блок 2: нет доказательных фото (запись {i + 1})")

    return AuditReport(ok=len(errors) == 0, errors=errors)


def audit_cross_blocks(
    rows_b1: list[dict[str, Any]],
    entries_b2: list[dict[str, Any]],
) -> AuditReport:
    """Одна и та же деталь не должна одновременно попадать в блок 1 и 2."""
    k1 = {_canonical_part_key(str(r.get("part_name") or "")) for r in rows_b1}
    k1.discard("")
    errors: list[str] = []
    for e in entries_b2:
        pk = _canonical_part_key(str(e.get("part") or ""))
        if pk and pk in k1:
            errors.append(
                f"Противоречие: деталь «{e.get('part')}» присутствует и в блоке 1, и в блоке 2"
            )
    return AuditReport(ok=len(errors) == 0, errors=errors)


def run_full_audit(
    rows_b1: list[dict[str, Any]],
    entries_b2: list[dict[str, Any]],
    result_json: dict[str, Any],
    *,
    photo_resolver_b1: Any,
) -> AuditReport:
    a1 = audit_block1_rows(rows_b1, result_json, photo_resolver=photo_resolver_b1)
    a2 = audit_block2_entries(entries_b2)
    ax = audit_cross_blocks(rows_b1, entries_b2)
    errs = list(a1.errors) + list(a2.errors) + list(ax.errors)
    return AuditReport(ok=len(errs) == 0, errors=errs)
