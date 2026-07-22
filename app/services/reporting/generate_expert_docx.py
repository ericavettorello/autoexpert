"""
Генерация экспертного DOCX: только итоговый читаемый текст для заключения.
Технические сводки, счётчики pipeline, result_json и отладочные данные в файл не попадают.
"""

import re
from pathlib import Path
from typing import Any, Callable

from docx import Document
from docx.shared import Inches
from docx.table import Table

from app.core.config import settings
from app.core.logger import get_logger
from app.db.session import SessionLocal
from app.services.privacy.pii_anonymizer import restore_obj
from app.services.privacy.pii_mapping_store import DbPiiMappingStore, get_memory_store
from app.services.parsing.analyze_damage_sources import (
    _canonical_part_key,
    _description_merge_key,
)
from app.services.reporting.damage_export_normalize import (
    assign_row_numbers_export_rows,
    build_export_damage_rows,
    dedupe_question2_enumeration,
    merge_docx_export_rows_by_part,
)
from app.services.reporting.export_source_resolve import (
    build_document_id_to_filename,
    part_token_match_score,
)
from app.services.reporting.finalize_damage_description import finalize_damage_description
from app.services.parsing.text_photo_matching import (
    client_phrase_for_match_row,
    enhance_photo_only_description,
    lookup_text_photo_row,
)
from app.services.reporting.docx_dtp_split import (
    classify_export_row_related_to_dtp,
    collect_photo_filenames_photo_only_item,
    collect_row_photo_filenames_evidence,
    reason_not_related_export_row,
    recency_label_for_export_row,
    relation_label_photo_item,
    synthetic_export_row_from_photo_item,
)
from app.services.reporting.docx_expert_style import (
    build_dtp_relation_basis,
    docx_text_contains_banned_style,
    infer_damage_recency,
    sanitize_insufficient_photo_summary,
    strip_expert_banned_phrases,
)
from app.services.reporting.docx_photo_catalog import (
    build_block3_catalog_lines,
    build_skipped_photo_lines,
)
from app.services.reporting.expert_conclusion_audit import run_audit_loop

logger = get_logger(__name__)

# Подстроки, которые недопустимы в теле DOCX (логика/JSON/отладка).
_DOCX_FORBIDDEN_SUBSTRINGS: tuple[str, ...] = (
    "result_json",
    "damage_counts",
    "dropped_damage_rows",
    "question_1_analysis",
    "question_1_gpt",
    "extraction_mode",
    "pipeline",
    "merge_drop_trace",
    "damage_export_stats",
    "reanalysis_diff",
    "document_set_signature",
    "damage_analysis_snapshot",
    "сырых строк",
    "кандидатов на экспорт",
    "ветка заполнения",
    "режим извлечения",
    "краткий итог по повреждениям",
    "export_source_branch",
    "final_docx_table",
    "raw_extracted_count",
    "question_1_merge",
    "gpt (q1)",
    "трассировк",
    "merge_drop",
)


class DocxTechnicalLeakError(RuntimeError):
    """В текст документа попали внутренние термины — генерация прервана."""


def _collect_docx_plain_text(doc: Document) -> str:
    parts: list[str] = []

    def walk_cell(cell: Any) -> None:
        for p in cell.paragraphs:
            parts.append(p.text)
        for nt in cell.tables:
            walk_table(nt)

    def walk_table(table: Table) -> None:
        for row in table.rows:
            for cell in row.cells:
                walk_cell(cell)

    for p in doc.paragraphs:
        parts.append(p.text)
    for t in doc.tables:
        walk_table(t)
    return "\n".join(parts)


def assert_docx_text_has_no_technical_leak(doc: Document) -> None:
    blob = _collect_docx_plain_text(doc)
    low = blob.lower()
    for pat in _DOCX_FORBIDDEN_SUBSTRINGS:
        pl = pat.lower()
        if pl in low:
            msg = f"TECHNICAL DATA LEAK INTO DOCX: forbidden fragment {pat!r}"
            logger.error(msg)
            raise DocxTechnicalLeakError(msg)


def assert_docx_expert_style_ok(doc: Document) -> None:
    """Запрещённые для экспертного стиля лексемы (видно, наблюдается, …) — в тексте DOCX не допускаются."""
    blob = _collect_docx_plain_text(doc)
    bad = docx_text_contains_banned_style(blob)
    if bad:
        msg = f"DOCX expert style: forbidden lexemes: {bad!r}"
        logger.error(msg)
        raise DocxTechnicalLeakError(msg)


def _sanitize_cell_text(value: Any) -> str:
    """
    Текст для Word: только символы, допустимые в XML 1.0.
    Управляющие коды и несуррогатные пары ломают document.xml — Word не открывает файл.
    """
    s = "" if value is None else str(value)
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", s)
    out: list[str] = []
    for ch in s:
        o = ord(ch)
        if o in (0x9, 0xA, 0xD) or 0x20 <= o <= 0xD7FF or 0xE000 <= o <= 0xFFFD:
            out.append(ch)
        elif 0x10000 <= o <= 0x10FFFF:
            out.append(ch)
        else:
            out.append(" ")
    return "".join(out)


def _restore_for_docx(case_id: int, result_json: dict[str, Any]) -> dict[str, Any]:
    """Страховка: вернуть исходные значения вместо ***МЕТОК***, если остались в result_json."""
    try:
        if settings.PII_USE_MEMORY_STORE:
            store = get_memory_store()
            return restore_obj(case_id, result_json, store)
        session = SessionLocal()
        try:
            store = DbPiiMappingStore(session)
            if store.count_entities(case_id) == 0:
                return result_json
            restored = restore_obj(case_id, result_json, store)
            logger.info(
                "[case_id=%s] DOCX PII restore_ok entities=%s",
                case_id,
                store.count_entities(case_id),
            )
            return restored
        finally:
            session.close()
    except Exception as e:
        logger.warning(
            "[case_id=%s] DOCX PII restore skipped: %s",
            case_id,
            type(e).__name__,
        )
        return result_json


def ensure_export_dir(case_id: int) -> Path:
    """Создаёт каталог storage/cases/{case_id}/exports/ и возвращает его путь."""
    base = Path(settings.STORAGE_DIR)
    export_dir = base / "cases" / str(case_id) / "exports"
    export_dir.mkdir(parents=True, exist_ok=True)
    return export_dir


def add_title(doc: Document, case: Any) -> None:
    """Краткий титул без технических сводок и result_summary."""
    doc.add_heading("Заключение по материалам дела", level=0)
    doc.add_paragraph(f"Номер дела: {_sanitize_cell_text(getattr(case, 'case_number', '—'))}")
    doc.add_paragraph()


SECTION_1_LABEL = "РАЗДЕЛ 1"
SECTION_2_LABEL = "РАЗДЕЛ 2"

QUESTION_1_TITLE = (
    "1. Каковы перечень и характер повреждений транспортного средства потерпевшего?"
)

QUESTION_2_TITLE = (
    "2. Какие повреждения получило транспортное средство потерпевшего при обстоятельствах, "
    "указанных в заявлении о страховом случае, в документах, оформленных компетентными органами, "
    "и в иных документах, содержащих информацию относительно указанных обстоятельств?"
)

INTRO_BEFORE_DAMAGE_TABLE = (
    "Порядок подготовки перечня: сначала учитываются все фотоматериалы по делу, затем повреждения "
    "группируются по деталям и в каждой строке таблицы объединяются все виды повреждений этой детали; "
    "таблица формируется после группировки. На основании предоставленных материалов выявлены следующие "
    "повреждения транспортного средства:"
)

BLOCK1_TITLE = "Блок 1. Повреждения, относимые к обстоятельствам ДТП"

BLOCK2_TITLE = "Блок 2. Повреждения, не относящиеся к обстоятельствам ДТП"

BLOCK3_TITLE = "Блок 3. Полный перечень фотоматериалов с привязкой к повреждениям"

Q2_FALLBACK_TEXT = (
    "Недостаточно данных для достоверного определения соответствия повреждений обстоятельствам ДТП."
)

Q2_FALLBACK_NOTE_DEFAULT = (
    "Примечание: анализ выполнен с использованием резервного алгоритма. "
    "Рекомендуется повторить анализ."
)

# Таблица блока 1 — 3 колонки (как в типовой форме заключения): деталь, характер, фото
_DAMAGE_TABLE_COL_WIDTHS_INCHES = (
    Inches(2.3),  # Наименование детали
    Inches(4.7),  # Характер повреждения
    Inches(2.0),  # Фото (имена файлов)
)


def _apply_damage_table_column_widths(table: Table) -> None:
    """
    Фиксированные пропорции колонок через публичный API python-docx.
    Не трогаем table._tbl, не задаём cell.width и table.width — иначе Word часто не открывает файл.
    """
    assert len(table.columns) == 3, "таблица блока 1 должна иметь ровно 3 колонки"
    if hasattr(table, "autofit"):
        table.autofit = False
    for idx, width in enumerate(_DAMAGE_TABLE_COL_WIDTHS_INCHES):
        table.columns[idx].width = width


def _format_block1_photo_cell(row_data: dict[str, Any], result_json: dict[str, Any]) -> str:
    """Колонка «Фото»: только реальные имена из сопоставления; иначе «фото отсутствуют»."""
    raw = row_data.get("export_photo_filenames")
    if isinstance(raw, list) and raw:
        return ", ".join(_sanitize_cell_text(str(x)) for x in raw if x)
    photos = collect_row_photo_filenames_evidence(row_data, result_json)
    if photos:
        return ", ".join(_sanitize_cell_text(p) for p in photos)
    return "фото отсутствуют"


def _block1_character_damage_cell(row_data: dict[str, Any], result_json: dict[str, Any]) -> str:
    """
    Колонка «характер повреждения»: при отсутствии доказательных фото — обязательная формулировка
    о неподтверждении по фотоматериалам; при наличии фото — итоговое описание по правилам finalize.
    """
    photo_cell = _format_block1_photo_cell(row_data, result_json)
    desc_raw = str(row_data.get("damage_description") or "—")
    part = row_data.get("part_name")
    desc = finalize_damage_description(desc_raw, part)
    if photo_cell == "фото отсутствуют":
        unconf = "Характер повреждения по фотоматериалам не подтверждён"
        if desc not in ("-", "—", "") and len(desc) >= 10:
            return _sanitize_cell_text(f"{desc}. {unconf}")
        return _sanitize_cell_text(unconf)
    return _sanitize_cell_text(desc)


def add_damage_table_from_rows(
    doc: Document,
    rows: list[dict[str, Any]],
    result_json: dict[str, Any],
) -> None:
    """
    Таблица блока 1: 3 колонки (наименование детали, характер повреждения, фото).
    Синтетические строки «только по фото» задают export_photo_filenames.
    """
    if not rows:
        doc.add_paragraph(
            _sanitize_cell_text(
                "Повреждения, относимые к обстоятельствам ДТП, по представленным материалам не выделены."
            )
        )
        doc.add_paragraph()
        return

    table = doc.add_table(rows=1 + len(rows), cols=3)
    table.style = "Table Grid"

    header = table.rows[0].cells
    header[0].text = _sanitize_cell_text(
        "Наименование повреждённых деталей (узлов и агрегатов)"
    )
    header[1].text = _sanitize_cell_text(
        "Описание повреждений (формат: тип повреждения: конкретика (лёгкое / среднее / сильное); пункты через «;»)"
    )
    header[2].text = _sanitize_cell_text("Фото")

    for i, row_data in enumerate(rows):
        row = table.rows[i + 1].cells
        row[0].text = _sanitize_cell_text(str(row_data.get("part_name") or "—"))
        row[1].text = _block1_character_damage_cell(row_data, result_json)
        row[2].text = _sanitize_cell_text(_format_block1_photo_cell(row_data, result_json))

    _apply_damage_table_column_widths(table)

    doc.add_paragraph()


def _write_block2_damage_item(
    doc: Document,
    part: str,
    damage_desc: str,
    reason: str,
    recency: str,
    photo_filenames: list[str],
) -> None:
    """Блок 2: [деталь с зоной] — [повреждение]; причина; давность; перечень фото."""
    line1 = f"{part} — {damage_desc}"
    doc.add_paragraph(_sanitize_cell_text(strip_expert_banned_phrases(line1)))
    doc.add_paragraph(_sanitize_cell_text(f"Причина: {strip_expert_banned_phrases(reason)}"))
    doc.add_paragraph(_sanitize_cell_text(f"Давность: {recency}"))
    doc.add_paragraph()
    if photo_filenames:
        doc.add_paragraph(_sanitize_cell_text("Фото:"))
        for fn in photo_filenames:
            doc.add_paragraph(_sanitize_cell_text(f"- {fn}"))
    else:
        doc.add_paragraph(_sanitize_cell_text("Фото:"))
        doc.add_paragraph(_sanitize_cell_text("фото отсутствуют"))
    doc.add_paragraph()


def _photo_filenames_for_audit_row(
    row_data: dict[str, Any],
    result_json: dict[str, Any],
) -> list[str]:
    """Список имён файлов для аудита блока 1 (как в таблице, без строки «фото отсутствуют»)."""
    raw = row_data.get("export_photo_filenames")
    if isinstance(raw, list) and raw:
        return [str(x) for x in raw if x]
    return collect_row_photo_filenames_evidence(row_data, result_json)


def collect_block1_block2_payload(
    result_json: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Собирает строки блока 1 и записи блока 2 до записи в документ (для внутреннего аудита).
    """
    raw = build_export_damage_rows(result_json)
    dtp_raw: list[dict[str, Any]] = []
    not_dtp_raw: list[dict[str, Any]] = []
    for r in raw:
        if classify_export_row_related_to_dtp(r, result_json):
            dtp_raw.append(r)
        else:
            not_dtp_raw.append(r)

    items = result_json.get("additional_photo_damages")
    if not isinstance(items, list) or not items:
        tpm = result_json.get("text_photo_matching") or {}
        raw_po = tpm.get("photo_only_findings") or []
        items = raw_po if isinstance(raw_po, list) else []

    extras: list[dict[str, Any]] = []
    photo_only_not_dtp: list[dict[str, Any]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        lbl = relation_label_photo_item(it)
        if lbl == "не связано":
            photo_only_not_dtp.append(it)
        elif lbl in ("связано", "неопределённо"):
            extras.append(synthetic_export_row_from_photo_item(it))

    combined = merge_docx_export_rows_by_part(dtp_raw + extras)
    rows_b1 = assign_row_numbers_export_rows(combined)

    ac = (
        result_json.get("accident_context")
        if isinstance(result_json.get("accident_context"), dict)
        else {}
    )

    entries_b2: list[dict[str, Any]] = []
    for r in not_dtp_raw:
        part = str(r.get("part_name") or "—")
        desc = finalize_damage_description(str(r.get("damage_description") or "—"), part)
        reason = reason_not_related_export_row(r, result_json)
        rec = recency_label_for_export_row(r)
        photos = collect_row_photo_filenames_evidence(r, result_json)
        entries_b2.append(
            {
                "part": part,
                "damage_desc": desc,
                "reason": reason,
                "recency": rec,
                "photos": photos,
            }
        )

    for it in photo_only_not_dtp:
        part = str(it.get("part") or "—")
        desc = strip_expert_banned_phrases(enhance_photo_only_description(it))
        reason = build_dtp_relation_basis(it, ac, "не связано")
        rec = str(it.get("damage_recency") or "").strip()
        if not rec:
            rec, _ = infer_damage_recency(
                str(it.get("comment") or ""), str(it.get("damage_type") or "")
            )
        photos = collect_photo_filenames_photo_only_item(it)
        entries_b2.append(
            {
                "part": part,
                "damage_desc": desc,
                "reason": reason,
                "recency": rec,
                "photos": photos,
            }
        )

    return rows_b1, entries_b2


def add_block1_and_block2_damage_sections(doc: Document, result_json: dict[str, Any]) -> None:
    """
    Блок 1 — таблица: одна деталь = одна строка; повреждения и фото по детали объединены; доп. строки по фото
    сливаются с основной строкой той же детали.
    Блок 2 — позиции вне ДТП: [деталь] — [повреждение]; причина; давность (свежее / старое / неопределённое); фото.
    """
    rows_b1, entries_b2 = collect_block1_block2_payload(result_json)
    rows_b1, entries_b2, _audit_fixes, audit_passed = run_audit_loop(
        result_json,
        rows_b1,
        entries_b2,
        _photo_filenames_for_audit_row,
    )
    if not audit_passed:
        logger.warning(
            "[expert_docx] разделы повреждений собраны с неснятыми замечаниями аудита блоков 1–2"
        )

    p_b1 = doc.add_paragraph()
    r_b1 = p_b1.add_run(_sanitize_cell_text(BLOCK1_TITLE))
    r_b1.bold = True
    doc.add_paragraph()
    doc.add_paragraph(INTRO_BEFORE_DAMAGE_TABLE)
    add_damage_table_from_rows(doc, rows_b1, result_json)

    p_b2 = doc.add_paragraph()
    r_b2 = p_b2.add_run(_sanitize_cell_text(BLOCK2_TITLE))
    r_b2.bold = True
    doc.add_paragraph()

    has_b2 = False
    for e in entries_b2:
        has_b2 = True
        part = str(e.get("part") or "—")
        desc = str(e.get("damage_desc") or "—")
        reason = str(e.get("reason") or "")
        rec = str(e.get("recency") or "")
        photos = list(e.get("photos") or [])
        _write_block2_damage_item(doc, part, desc, reason, rec, photos)

    if not has_b2:
        doc.add_paragraph(
            _sanitize_cell_text(
                "Повреждения вне связи с обстоятельствами ДТП по материалам дела не выделены."
            )
        )
        doc.add_paragraph()

    add_block3_photo_catalog_section(doc, result_json)


def add_block3_photo_catalog_section(doc: Document, result_json: dict[str, Any]) -> None:
    """
    Блок 3: все снимки из vision_analysis с привязкой (данные модели + правила неопределённости).
    Дополнительно — файлы из комплекта, по которым анализ не дал результата.
    """
    p_b3 = doc.add_paragraph()
    r_b3 = p_b3.add_run(_sanitize_cell_text(BLOCK3_TITLE))
    r_b3.bold = True
    doc.add_paragraph()

    lines = build_block3_catalog_lines(result_json)
    if not lines:
        doc.add_paragraph(
            _sanitize_cell_text(
                "По результатам визуального анализа перечень снимков с привязкой к деталям "
                "не сформирован (фотоматериалы не обработаны или отсутствуют)."
            )
        )
    else:
        for line in lines:
            doc.add_paragraph(_sanitize_cell_text(line))

    skipped = build_skipped_photo_lines(result_json)
    if skipped:
        doc.add_paragraph()
        doc.add_paragraph(_sanitize_cell_text("Файлы из комплекта без результата анализа:"))
        for s in skipped:
            doc.add_paragraph(_sanitize_cell_text(s))

    doc.add_paragraph()


def _fix_mojibake_filename(s: str) -> str:
    """
    Исправляет типичную «кракозябру»: UTF-8 прочитан как cp1252/latin-1.
    Если уже есть кириллица — возвращает как есть.
    """
    if not s:
        return ""
    t = s.strip()
    if any("\u0400" <= c <= "\u04FF" for c in t):
        return t
    for enc in ("cp1252", "latin-1"):
        try:
            fixed = t.encode(enc, errors="strict").decode("utf-8")
            if fixed and any("\u0400" <= c <= "\u04FF" for c in fixed):
                return fixed.strip()
        except (UnicodeDecodeError, UnicodeEncodeError):
            continue
    return t


def _basename_short(path_like: str) -> str:
    """Короткое имя файла: без storage/, без абсолютных путей, только последний сегмент."""
    raw = _fix_mojibake_filename(str(path_like or ""))
    if not raw:
        return ""
    s = raw.replace("\\", "/").strip()
    pos = s.lower().rfind("storage/")
    if pos >= 0:
        s = s[pos + len("storage/") :].lstrip("/")
    if len(s) > 2 and s[1] == ":":
        s = s[2:].lstrip("/\\")
    parts = [p for p in s.split("/") if p and p not in (".", "..")]
    return parts[-1] if parts else raw


def _format_one_source_note(
    source_path: str,
    archive_member_name: str | None,
) -> str:
    """Одна цепочка для «Примечание»: archive.zip -> inner.jpg при наличии члена архива."""
    base = _basename_short(source_path)
    if not base:
        return ""
    am = (archive_member_name or "").strip()
    if not am:
        return base
    am = am.replace("\\", "/").strip("/")
    am = _fix_mojibake_filename(am)
    return f"{base} -> {am}" if am else base


def _nd_primary_description_for_merge(nd: dict[str, Any]) -> str:
    descs = nd.get("descriptions") or []
    if isinstance(descs, list) and descs:
        return str(descs[0] or "").strip()
    return str(nd.get("damage_type") or "").strip()


def _ingest_q1_analysis_sources(
    sources_obj: Any,
    id_to_fn: dict[int, str],
    add_one: Callable[[str], None],
) -> None:
    if not isinstance(sources_obj, list):
        return
    for s in sources_obj:
        if isinstance(s, int):
            try:
                fn = str(id_to_fn.get(int(s), "") or "").strip()
            except (TypeError, ValueError):
                fn = ""
            if fn:
                add_one(_format_one_source_note(fn, None))
        else:
            xs = str(s).strip() if s else ""
            if xs:
                add_one(_format_one_source_note(xs, None))


def _fill_note_from_question_1_analysis(
    export_row: dict[str, Any],
    part_key: str,
    result_json: dict[str, Any],
    id_to_fn: dict[int, str],
    add_one: Callable[[str], None],
) -> None:
    """
    Для веток question_1_gpt / question_1_analysis в кандидатах нет source_filename;
    сырые damage_table.rows часто не сходятся по part_key с формулировкой GPT.
    В question_1_analysis.normalized_damages уже агрегированы sources (id или имя файла).
    """
    if not part_key:
        return
    q1a = result_json.get("question_1_analysis") or {}
    nd_list = q1a.get("normalized_damages") if isinstance(q1a, dict) else None
    if not isinstance(nd_list, list) or not nd_list:
        return

    cands: list[dict[str, Any]] = []
    for nd in nd_list:
        if not isinstance(nd, dict):
            continue
        p = str(nd.get("part") or "").strip()
        if _canonical_part_key(p) == part_key:
            cands.append(nd)
    if not cands:
        exp_part = str(export_row.get("part_name") or "").strip()
        loose: list[tuple[float, dict[str, Any]]] = []
        for nd in nd_list:
            if not isinstance(nd, dict):
                continue
            p = str(nd.get("part") or "").strip()
            score = part_token_match_score(exp_part, p)
            if score >= 0.45:
                loose.append((score, nd))
        loose.sort(key=lambda x: -x[0])
        cands = [nd for _s, nd in loose]
    if not cands:
        return

    if len(cands) == 1:
        _ingest_q1_analysis_sources(cands[0].get("sources"), id_to_fn, add_one)
        return

    dk_e = _description_merge_key(str(export_row.get("damage_description") or ""))
    by_dk = [
        nd
        for nd in cands
        if _description_merge_key(_nd_primary_description_for_merge(nd)) == dk_e
    ]
    if len(by_dk) == 1:
        _ingest_q1_analysis_sources(by_dk[0].get("sources"), id_to_fn, add_one)
        return

    exp_low = str(export_row.get("damage_description") or "").strip().lower()
    fuzzy: list[dict[str, Any]] = []
    if exp_low and exp_low not in ("—", "-", ""):
        for nd in cands:
            parts_blob = [
                str(d).lower() for d in (nd.get("descriptions") or []) if d
            ]
            blob = " ".join(parts_blob) or str(nd.get("damage_type") or "").lower()
            if exp_low in blob or (blob and blob in exp_low):
                fuzzy.append(nd)
    if len(fuzzy) == 1:
        _ingest_q1_analysis_sources(fuzzy[0].get("sources"), id_to_fn, add_one)
        return

    for nd in cands:
        _ingest_q1_analysis_sources(nd.get("sources"), id_to_fn, add_one)


def _ingest_best_loose_raw_damage_row(
    part_name: str,
    raw_rows: list[Any],
    ingest: Callable[[dict[str, Any]], None],
) -> None:
    """Одна сырая строка damage_table с максимальным совпадением part_name (GPT vs извлечённый текст)."""
    best_row: dict[str, Any] | None = None
    best_sc = 0.0
    for row in raw_rows:
        if not isinstance(row, dict):
            continue
        rpart = str(row.get("part_name") or "").strip()
        sc = part_token_match_score(part_name, rpart)
        if sc > best_sc:
            best_sc = sc
            best_row = row
    if best_row is not None and best_sc >= 0.45:
        ingest(best_row)


def _fallback_note_single_damage_source_document(
    result_json: dict[str, Any],
    id_to_fn: dict[int, str],
    add_one: Callable[[str], None],
) -> None:
    """
    Если все строки повреждений из одного damage_sources-документа — указать его в примечании
    (когда по детали сопоставить не удалось).
    """
    routing = result_json.get("analysis_routing") or {}
    ds = routing.get("damage_sources") or []
    if not isinstance(ds, list):
        return
    fns: list[str] = []
    seen: set[str] = set()
    for d in ds:
        did = d.get("document_id") if isinstance(d, dict) else d
        if did is None:
            continue
        try:
            fn = str(id_to_fn.get(int(did), "") or "").strip()
        except (TypeError, ValueError):
            fn = ""
        if fn and fn not in seen:
            seen.add(fn)
            fns.append(fn)
    if len(fns) == 1:
        add_one(_format_one_source_note(fns[0], None))


def _fallback_note_all_damage_source_documents(
    result_json: dict[str, Any],
    id_to_fn: dict[int, str],
    add_one: Callable[[str], None],
) -> None:
    """
    Если в деле несколько документов damage_sources и по строке не удалось сузить источник —
    перечислить все такие файлы (лучше, чем прочерк).
    """
    routing = result_json.get("analysis_routing") or {}
    ds = routing.get("damage_sources") or []
    if not isinstance(ds, list) or len(ds) < 2:
        return
    fns: list[str] = []
    seen: set[str] = set()
    for d in ds:
        did = d.get("document_id") if isinstance(d, dict) else d
        if did is None:
            continue
        try:
            fn = str(id_to_fn.get(int(did), "") or "").strip()
        except (TypeError, ValueError):
            fn = ""
        if fn and fn not in seen:
            seen.add(fn)
            fns.append(fn)
    if len(fns) < 2:
        return
    for fn in fns:
        add_one(_format_one_source_note(fn, None))


def _collect_primenenie_note_for_export_row(
    export_row: dict[str, Any],
    result_json: dict[str, Any],
) -> str:
    """
    Текст колонки «Примечание»: источники (короткие имена файлов), через '; '.
    Строки экспорта уже могут содержать source_filenames (ветки GPT / question_1_analysis).
    Далее: damage_table по детали, document_id → filename, архив zip -> член;
    при необходимости — question_1_analysis, лучшая сырая строка, один или все damage_sources.
    """
    id_to_fn = build_document_id_to_filename(result_json)
    raw_rows = (result_json.get("damage_table") or {}).get("rows") or []

    part_name = str(export_row.get("part_name") or "").strip()
    # assign_row_numbers_export_rows убирает служебные _ключи; ключа детали достаточно из part_name
    pk = _canonical_part_key(part_name)

    out: list[str] = []
    seen: set[str] = set()

    def add_one(display: str) -> None:
        d = display.strip()
        if not d or d in seen:
            return
        seen.add(d)
        out.append(d)

    def ingest(candidate: dict[str, Any]) -> None:
        am_raw = candidate.get("archive_member_name")
        am_opt = str(am_raw).strip() if am_raw else ""
        sfl = candidate.get("source_filenames")
        if isinstance(sfl, list):
            for x in sfl:
                xs = str(x).strip() if x else ""
                if xs:
                    add_one(_format_one_source_note(xs, am_opt or None))
        sf = str(candidate.get("source_filename") or "").strip()
        if sf:
            add_one(_format_one_source_note(sf, am_opt or None))
        did = candidate.get("document_id")
        if did is not None:
            try:
                fn = str(id_to_fn.get(int(did), "") or "").strip()
            except (TypeError, ValueError):
                fn = ""
            if fn:
                add_one(_format_one_source_note(fn, am_opt or None))

    for row in raw_rows:
        if not isinstance(row, dict):
            continue
        rpart = str(row.get("part_name") or "").strip()
        if _canonical_part_key(rpart) != pk:
            continue
        ingest(row)

    if not out:
        _ingest_best_loose_raw_damage_row(part_name, raw_rows, ingest)

    ingest(export_row)

    if not out:
        _fill_note_from_question_1_analysis(export_row, pk, result_json, id_to_fn, add_one)

    if not out:
        _fallback_note_single_damage_source_document(result_json, id_to_fn, add_one)

    if not out:
        _fallback_note_all_damage_source_documents(result_json, id_to_fn, add_one)

    tpm = result_json.get("text_photo_matching") or {}
    desc_lookup = str(
        export_row.get("damage_description_raw_for_match")
        or export_row.get("damage_description")
        or ""
    )
    mrow = lookup_text_photo_row(
        part_name,
        desc_lookup,
        tpm if isinstance(tpm, dict) else None,
    )
    photo_phrase = ""
    if isinstance(mrow, dict) and mrow:
        photo_phrase = client_phrase_for_match_row(mrow).strip()
        if not photo_phrase and str(mrow.get("match_status") or "") == "insufficient_photo_evidence":
            raw_sum = str(mrow.get("photo_evidence_summary") or "").strip()
            photo_phrase = sanitize_insufficient_photo_summary(raw_sum) if raw_sum else ""

    if not out:
        return photo_phrase if photo_phrase else "-"

    base = "; ".join(out)
    if photo_phrase:
        return f"{base}; {photo_phrase}"
    return base


def collect_classification_filenames(result_json: dict[str, Any]) -> list[str]:
    """Уникальные filename из document_classification.documents, порядок как в списке."""
    seen: set[str] = set()
    ordered: list[str] = []
    dc = result_json.get("document_classification") or {}
    for d in dc.get("documents") or []:
        if not isinstance(d, dict):
            continue
        fn = str(d.get("filename") or "").strip()
        if not fn or fn in seen:
            continue
        seen.add(fn)
        ordered.append(fn)
    return ordered


def add_expert_conclusion_body(doc: Document, result_json: dict[str, Any]) -> None:
    """
    Классическая структура: РАЗДЕЛ 1 → вопрос 1 → ввод перед таблицей → таблица;
    РАЗДЕЛ 2 → вопрос 2 → примечание (при fallback) → ответ; источники.
    """
    q2 = result_json.get("question_2_final") or {}

    # --- РАЗДЕЛ 1 ---
    p_sec1 = doc.add_paragraph()
    r_sec1 = p_sec1.add_run(SECTION_1_LABEL)
    r_sec1.bold = True
    doc.add_paragraph()

    p_q1 = doc.add_paragraph()
    r_q1 = p_q1.add_run(QUESTION_1_TITLE)
    r_q1.bold = True

    doc.add_paragraph()
    add_block1_and_block2_damage_sections(doc, result_json)

    # --- РАЗДЕЛ 2 ---
    p_sec2 = doc.add_paragraph()
    r_sec2 = p_sec2.add_run(SECTION_2_LABEL)
    r_sec2.bold = True
    doc.add_paragraph()

    p_q2 = doc.add_paragraph()
    r_q2 = p_q2.add_run(QUESTION_2_TITLE)
    r_q2.bold = True

    if q2.get("fallback_used") is True:
        notice = strip_expert_banned_phrases(
            _sanitize_cell_text(str(q2.get("expert_notice") or "").strip())
        )
        if not notice:
            notice = Q2_FALLBACK_NOTE_DEFAULT
        para_note = doc.add_paragraph()
        run_note = para_note.add_run(notice)
        run_note.italic = True

    a2_raw = str(q2.get("final_answer") or "").strip()
    a2 = _sanitize_cell_text(dedupe_question2_enumeration(a2_raw))
    a2 = strip_expert_banned_phrases(a2)
    if not a2:
        a2 = Q2_FALLBACK_TEXT
    doc.add_paragraph(a2)
    doc.add_paragraph()

    # --- Источники (только классификация) ---
    p_src = doc.add_paragraph()
    r_src = p_src.add_run("Источники:")
    r_src.bold = True

    sources = collect_classification_filenames(result_json)
    if not sources:
        doc.add_paragraph("Список документов не сформирован.")
    else:
        for i, fn in enumerate(sources, start=1):
            doc.add_paragraph(_sanitize_cell_text(f"{i}. {fn}"))

    doc.add_paragraph()


QUESTIONS_DOC_HEADING = "Ответы по вопросам 1 и 2"


def add_questions_only_document_header(doc: Document, case: Any) -> None:
    """Заголовок отдельного файла: только вопросы 1–2 (без извлечения текста и предупреждений)."""
    doc.add_heading(QUESTIONS_DOC_HEADING, level=0)
    doc.add_paragraph(f"Номер дела: {_sanitize_cell_text(getattr(case, 'case_number', '—'))}")
    doc.add_paragraph(
        "Ниже — раздел 1 (перечень и характер повреждений) и раздел 2 (отнесение к обстоятельствам ДТП)."
    )
    doc.add_paragraph()


def generate_questions_conclusion_docx(case: Any) -> str:
    """
    Отдельный обязательный DOCX: только РАЗДЕЛ 1 + РАЗДЕЛ 2 (таблица повреждений, источники, ответ по Вопросу 2).
    Файл: storage/cases/{case_id}/exports/expert_questions_{case_id}.docx
    """
    case_id = getattr(case, "id", 0)
    result_json = _restore_for_docx(case_id, getattr(case, "result_json", None) or {})

    export_dir = ensure_export_dir(case_id)
    filename = f"expert_questions_{case_id}.docx"
    out_path = export_dir / filename
    relative_path = f"cases/{case_id}/exports/{filename}"

    doc = Document()
    add_questions_only_document_header(doc, case)
    add_expert_conclusion_body(doc, result_json)
    assert_docx_text_has_no_technical_leak(doc)
    assert_docx_expert_style_ok(doc)
    doc.save(str(out_path))
    return relative_path


def generate_expert_docx(case: Any) -> str:
    """
    Полный DOCX по делу: титул дела, разделы 1–2 (таблица повреждений, источники, ответ по вопросу 2), перечень источников.
    Без технических сводок, метрик извлечения и предупреждений pipeline — см. логи и result_json.
    Сохраняет в storage/cases/{case_id}/exports/expert_result_{case_id}.docx.
    """
    case_id = getattr(case, "id", 0)
    result_json = _restore_for_docx(case_id, getattr(case, "result_json", None) or {})

    export_dir = ensure_export_dir(case_id)
    filename = f"expert_result_{case_id}.docx"
    out_path = export_dir / filename
    relative_path = f"cases/{case_id}/exports/{filename}"

    doc = Document()
    add_title(doc, case)
    add_expert_conclusion_body(doc, result_json)
    assert_docx_text_has_no_technical_leak(doc)
    assert_docx_expert_style_ok(doc)

    doc.save(str(out_path))
    return relative_path
