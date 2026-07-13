"""
Обработка дела: pipeline из шагов (context).

Pipeline: documents → step_extract_text → step_detect_document_types → step_extract_damages
→ step_analyze_damage_sources → step_question_1_gpt_analysis → step_damage_validation_layer → step_vision_analysis
→ step_match_text_and_photo_damages → step_extract_accident_context → step_question_2_damage_matching
→ step_question_2_final_summary → result_json → DONE.
Новые этапы добавляются в PIPELINE_STEPS без переписывания process_case_sync.
"""

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified
from typing import Any

from app.core.logger import get_logger
from app.models.case import Case
from app.models.document import Document
from app.services.parsing.analysis_router import route_documents_for_analysis
from app.services.parsing.detect_document_type import detect_document_type
from app.services.parsing.detect_document_type import detect_document_type_with_confidence
from app.services.parsing.analyze_damage_sources import analyze_damage_sources
from app.services.parsing.extract_damages import (
    append_zero_damage_pipeline_warnings,
    extract_damages_from_texts,
    needs_zero_damage_emphasis,
)
from app.services.parsing.extract_text import extract_text_from_documents
from app.services.llm.damage_validation_layer import validate_damages_with_gpt
from app.services.llm.question1_gpt_analysis import analyze_question_1_with_gpt
from app.services.llm.question2_damage_matching import analyze_question_2_damage_matching
from app.services.llm.question2_final_summary import build_question_2_final_summary
from app.services.llm.vision_damage_analysis import analyze_photos_with_gpt
from app.services.parsing.photo_export_enrich import enrich_photo_export_metadata
from app.services.parsing.text_photo_matching import (
    build_text_photo_matching,
    text_photo_matching_on_error,
)
from app.services.parsing.extract_accident_context import (
    accident_context_failure,
    extract_accident_context,
)
from app.services.reporting.damage_export_normalize import (
    assign_row_numbers_export_rows,
    build_export_damage_rows,
    compute_damage_metrics,
)
from app.services.reporting.reanalysis_diff import (
    build_document_set_fingerprint,
    compute_reanalysis_diff_block,
    make_damage_analysis_snapshot,
)
from app.services.reporting.generate_expert_docx import (
    _collect_primenenie_note_for_export_row,
    generate_expert_docx,
    generate_questions_conclusion_docx,
)

logger = get_logger("app.case_processing")

# Только при ветке question_1_gpt и если итоговых строк меньше, чем сырых извлечённых (не для DOCX).
_GPT_MISMATCH_SHORT_FOR_RESULT_SUMMARY = (
    "В итоговую таблицу включена нормализованная выборка повреждений, сформированная моделью GPT "
    "на основании извлечённых данных."
)
_GPT_MISMATCH_DETAIL_FOR_UI = (
    "Итоговая таблица сформирована по нормализованному списку повреждений, подготовленному моделью GPT; "
    "поэтому количество строк может отличаться от количества исходно извлечённых записей."
)


def _gpt_count_mismatch(exp_ct: int, raw_ex: int, export_branch: str) -> bool:
    return exp_ct < raw_ex and export_branch == "question_1_gpt"


def _export_source_label_ru(branch: str) -> str:
    b = (branch or "").strip()
    if b == "question_1_gpt":
        return "модель GPT (вопрос 1)"
    if b == "question_1_analysis":
        return "правило-based анализ (вопрос 1)"
    return "сырые строки извлечения (damage_table)"


_ARCHIVE_DOC_TYPES = frozenset({"archive_photos", "archive_other"})


def _all_classified_documents_are_archives(result_json: dict[str, Any]) -> bool:
    """
    True, если ни из одного документа не извлечён текст и все классифицированы как архивы.
    В этом случае подсказка про OCR/Poppler вводит в заблуждение — нужны PDF/DOCX, а не «починка OCR».
    """
    te = result_json.get("text_extraction") or {}
    summary = te.get("summary") or {}
    if summary.get("text_extracted_count", 0) != 0:
        return False
    if summary.get("total_documents", 0) == 0:
        return False
    dc = result_json.get("document_classification") or {}
    docs = dc.get("documents") or []
    if not docs:
        return False
    return all(
        isinstance(d, dict) and d.get("doc_type") in _ARCHIVE_DOC_TYPES for d in docs
    )


def step_extract_text(context: dict[str, Any]) -> dict[str, Any]:
    """
    Шаг: извлечение текста из документов, обновление статусов документов, заполнение text_extraction в result_json.
    """
    db = context["db"]
    case_id = context["case_id"]
    docs = context["documents"]
    logger.info(f"[case_id={case_id}] Начато извлечение текста из документов: {len(docs)} шт.")
    text_results = extract_text_from_documents(docs)
    context["text_results"] = text_results

    doc_results_by_id = {r["document_id"]: r for r in text_results}
    for doc in docs:
        res = doc_results_by_id.get(doc.id, {})
        if res.get("is_text_extracted"):
            doc.status = "processed"
            doc.error_message = None
        else:
            # Фото не обрабатываем на этом этапе (без vision). Для них отсутствие текста не считаем ошибкой.
            inferred_type = detect_document_type(doc.filename, doc.file_type, None)
            if inferred_type in ("photo", "archive_photos", "archive_other"):
                doc.status = "processed"
                doc.error_message = None
            else:
                doc.status = "error"
                doc.error_message = "; ".join(res.get("warnings", [])) or "Текст не извлечён"

    warnings_count = sum(len(r.get("warnings", [])) for r in text_results)
    extracted = sum(1 for r in text_results if r.get("is_text_extracted"))
    logger.info(f"[case_id={case_id}] Извлечено документов: {extracted}/{len(text_results)}, предупреждений: {warnings_count}")
    if warnings_count:
        for r in text_results:
            for w in r.get("warnings", []):
                logger.warning(f"[case_id={case_id}] OCR/извлечение: {w}")
    context["result_json"]["text_extraction"] = {
        "documents": text_results,
        "summary": {
            "total_documents": len(text_results),
            "text_extracted_count": sum(1 for r in text_results if r.get("is_text_extracted")),
            "warnings_count": warnings_count,
        },
    }
    return context


def step_detect_document_types(context: dict[str, Any]) -> dict[str, Any]:
    """
    Шаг: rule-based определение типов документов + маршрутизация анализа.

    Заполняет в result_json:
    - document_classification
    - analysis_routing
    - analysis_targets (заготовка)
    """
    case_id = context["case_id"]
    db: Session = context["db"]
    docs: list[Document] = context["documents"]
    text_results: list[dict[str, Any]] = context["text_results"] or []

    logger.info(f"[case_id={case_id}] Начато определение типов документов: {len(docs)} шт.")

    text_by_id = {r.get("document_id"): r for r in text_results if r.get("document_id") is not None}

    classified_documents: list[dict[str, Any]] = []
    summary: dict[str, int] = {}

    for doc in docs:
        r = text_by_id.get(doc.id, {}) or {}
        inferred_type, confidence = detect_document_type_with_confidence(
            doc.filename, doc.file_type, r.get("text")
        )
        doc.doc_type = inferred_type
        if r:
            r["doc_type"] = inferred_type
            r["confidence"] = round(confidence, 2)

        classified_documents.append(
            {
                "document_id": doc.id,
                "filename": doc.filename,
                "doc_type": inferred_type,
                "confidence": round(confidence, 2),
            }
        )
        summary[inferred_type] = summary.get(inferred_type, 0) + 1

    analysis_routing = route_documents_for_analysis(classified_documents)

    context["result_json"]["document_classification"] = {
        "documents": classified_documents,
        "summary": summary,
    }
    context["result_json"]["analysis_routing"] = analysis_routing
    context["result_json"]["analysis_targets"] = {
        "question_1": {
            "description": "Перечень и характер повреждений ТС потерпевшего",
            "sources": ["damage_sources"],
        },
        "question_2": {
            "description": "Повреждения, относящиеся к обстоятельствам ДТП",
            "sources": ["damage_sources", "circumstance_sources", "photo_sources"],
        },
    }

    logger.info(
        f"[case_id={case_id}] Классификация готова. "
        f"Состав: {', '.join([f'{k}={v}' for k, v in sorted(summary.items())])}"
    )

    # Фиксируем doc_type сразу после классификации, чтобы не потерять при падении следующих шагов.
    db.commit()

    return context


def step_extract_damages(context: dict[str, Any]) -> dict[str, Any]:
    """
    Шаг: извлечение повреждений из text_results, заполнение damage_table в result_json.
    """
    case_id = context["case_id"]
    text_results = context["text_results"]
    analysis_routing = context.get("result_json", {}).get("analysis_routing", {}) or {}
    damage_sources = analysis_routing.get("damage_sources", []) or []
    damage_ids = {
        (d.get("document_id") if isinstance(d, dict) else d) for d in damage_sources
    }
    damage_ids = {d for d in damage_ids if d is not None}

    logger.info(f"[case_id={case_id}] Начато извлечение повреждений из текстов")

    # В извлечении повреждений учитываем только документы, попавшие в damage_sources.
    if damage_ids:
        logger.info(
            f"[case_id={case_id}] Фильтр damage_sources активен: {len(damage_ids)} документов"
        )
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
        # extract_damages_from_texts ожидает document_id/filename присутствующими
        text_items = [i for i in text_items if i["document_id"] is not None and i["filename"] is not None]
    else:
        # На случай, если routing не был заполнен (например, при отладке/старых данных).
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
    append_zero_damage_pipeline_warnings(context["result_json"])
    summary_dm = damages_result.get("summary") or {}
    count = summary_dm.get("count", 0)
    ex_mode = summary_dm.get("extraction_mode", "")
    logger.info(
        f"[case_id={case_id}] Извлечено повреждений: {count} (extraction_mode={ex_mode})"
    )
    for w in damages_result.get("warnings", []):
        logger.warning(f"[case_id={case_id}] {w}")
    return context


def step_analyze_damage_sources(context: dict[str, Any]) -> dict[str, Any]:
    """
    Шаг Question 1: нормализация и дедупликация повреждений по damage_sources.
    Заполняет result_json["question_1_analysis"].
    """
    case_id = context["case_id"]
    logger.info(f"[case_id={case_id}] Начат анализ повреждений (damage_sources)")
    q1 = analyze_damage_sources(context)
    context["result_json"]["question_1_analysis"] = q1
    return context


def step_question_1_gpt_analysis(context: dict[str, Any]) -> dict[str, Any]:
    """
    Шаг: интеллектуальный слой Question 1 через ProxyAPI (GPT).
    Заполняет result_json["question_1_gpt"]; при ошибке — только поле error, pipeline не падает.
    """
    case_id = context["case_id"]
    result_json = context.setdefault("result_json", {})
    try:
        routing = result_json.get("analysis_routing") or {}
        damage_sources = routing.get("damage_sources") or []
        damage_table = result_json.get("damage_table") or {}
        text_results = context.get("text_results") or []
        q1a = result_json.get("question_1_analysis")
        result_json["question_1_gpt"] = analyze_question_1_with_gpt(
            case_id=case_id,
            damage_table=damage_table,
            damage_sources=damage_sources,
            text_results=text_results,
            question_1_analysis=q1a,
        )
    except Exception as e:
        logger.exception("[case_id=%s] Необработанная ошибка GPT Question 1: %s", case_id, e)
        result_json["question_1_gpt"] = {"error": f"GPT step failed: {e}"}
    return context


def step_damage_validation_layer(context: dict[str, Any]) -> dict[str, Any]:
    """
    Шаг: GPT-проверка качества повреждений (contradictions, duplicates, weak text, OCR…).
    Заполняет result_json["damage_validation"]; при ошибке — {"error": ...}, pipeline не падает.
    """
    case_id = context["case_id"]
    result_json = context.setdefault("result_json", {})
    try:
        result_json["damage_validation"] = validate_damages_with_gpt(
            case_id=case_id,
            damage_table=result_json.get("damage_table") or {},
            question_1_analysis=result_json.get("question_1_analysis"),
            question_1_gpt=result_json.get("question_1_gpt"),
        )
    except Exception as e:
        logger.exception("[case_id=%s] Damage validation error: %s", case_id, e)
        result_json["damage_validation"] = {"error": f"Damage validation failed: {e}"}
    return context


def step_vision_analysis(context: dict[str, Any]) -> dict[str, Any]:
    """
    Шаг: анализ фото (photo_sources) через Vision API; отдельный блок result_json['vision_analysis'].
    Сопоставление с текстовыми повреждениями — на следующем шаге step_match_text_and_photo_damages.
    """
    case_id = context["case_id"]
    result_json = context.setdefault("result_json", {})
    try:
        routing = result_json.get("analysis_routing") or {}
        photo_sources = routing.get("photo_sources") or []
        photo_ids: set[int] = set()
        for item in photo_sources:
            if isinstance(item, dict):
                did = item.get("document_id")
                if did is not None:
                    photo_ids.add(int(did))
            elif isinstance(item, int):
                photo_ids.add(item)

        docs_all: list[Document] = context.get("documents") or []
        docs_by_id = {d.id: d for d in docs_all}
        photo_docs: list[Document] = []
        # Основа: документы из photo_sources (doc_type=photo).
        for pid in sorted(photo_ids):
            doc = docs_by_id.get(pid)
            if doc is not None:
                photo_docs.append(doc)
        # Дополнительно: архивы фотоматериалов направляем в vision-слой как soft-skip,
        # чтобы причина была явно отражена в result_json["vision_analysis"]["skipped_files"].
        extra_archive_docs = [
            d
            for d in docs_all
            if getattr(d, "doc_type", None) in {"archive_photos"}
            and d.id not in photo_ids
        ]
        photo_docs.extend(extra_archive_docs)

        logger.info(
            "[case_id=%s] Vision step: photo_sources=%s, archive_photos=%s, total_for_vision=%s",
            case_id,
            len(photo_ids),
            len(extra_archive_docs),
            len(photo_docs),
        )

        result_json["vision_analysis"] = analyze_photos_with_gpt(
            case_id=case_id,
            photo_documents=photo_docs,
        )
    except Exception as e:
        logger.exception("[case_id=%s] Ошибка vision: %s", case_id, e)
        result_json["vision_analysis"] = {"error": f"Vision step failed: {e}"}
    return context


def step_match_text_and_photo_damages(context: dict[str, Any]) -> dict[str, Any]:
    """
    Слой сопоставления: текстовые повреждения (Question 1) ↔ находки по фото.
    Заполняет result_json['text_photo_matching'] и result_json['text_photo_matching_debug'].
    """
    case_id = context["case_id"]
    result_json = context.setdefault("result_json", {})
    try:
        out = build_text_photo_matching(result_json)
        result_json["text_photo_matching"] = out["text_photo_matching"]
        result_json["text_photo_matching_debug"] = out["text_photo_matching_debug"]
        result_json["photo_matches"] = out.get("photo_matches") or []
    except Exception as e:
        logger.exception("[case_id=%s] text_photo_matching: %s", case_id, e)
        out = text_photo_matching_on_error(result_json, str(e))
        result_json["text_photo_matching"] = out["text_photo_matching"]
        result_json["text_photo_matching_debug"] = out["text_photo_matching_debug"]
        result_json["photo_matches"] = out.get("photo_matches") or []
    return context


def step_extract_accident_context(context: dict[str, Any]) -> dict[str, Any]:
    """
    Шаг Question 2 (1/3): структурированный контекст ДТП из circumstance_sources.
    """
    case_id = context["case_id"]
    result_json = context.setdefault("result_json", {})
    try:
        routing = result_json.get("analysis_routing") or {}
        circumstance_sources = routing.get("circumstance_sources") or []
        text_results = context.get("text_results") or []
        result_json["accident_context"] = extract_accident_context(
            case_id=case_id,
            circumstance_sources=circumstance_sources,
            text_results=text_results,
        )
    except Exception as e:
        logger.exception("[case_id=%s] Ошибка extract_accident_context: %s", case_id, e)
        routing = result_json.get("analysis_routing") or {}
        result_json["accident_context"] = accident_context_failure(
            str(e),
            routing.get("circumstance_sources"),
        )
    return context


def step_question_2_damage_matching(context: dict[str, Any]) -> dict[str, Any]:
    """
    Шаг Question 2 (2/3): сопоставление повреждений с обстоятельствами ДТП.
    """
    case_id = context["case_id"]
    result_json = context.setdefault("result_json", {})
    try:
        result_json["question_2_analysis"] = analyze_question_2_damage_matching(
            case_id=case_id,
            accident_context=result_json.get("accident_context") or {},
            question_1_gpt=result_json.get("question_1_gpt"),
            question_1_analysis=result_json.get("question_1_analysis"),
            vision_analysis=result_json.get("vision_analysis"),
            damage_validation=result_json.get("damage_validation"),
            damage_table=result_json.get("damage_table"),
        )
    except Exception as e:
        logger.exception("[case_id=%s] Ошибка Question 2 matching: %s", case_id, e)
        result_json["question_2_analysis"] = {"error": str(e)}
    return context


def step_question_2_final_summary(context: dict[str, Any]) -> dict[str, Any]:
    """
    Шаг Question 2 (3/3): связный финальный ответ по таблице question_2_analysis.
    """
    case_id = context["case_id"]
    result_json = context.setdefault("result_json", {})
    try:
        result_json["question_2_final"] = build_question_2_final_summary(
            case_id=case_id,
            question_2_analysis=result_json.get("question_2_analysis") or {},
        )
    except Exception as e:
        logger.exception("[case_id=%s] Ошибка Question 2 final: %s", case_id, e)
        result_json["question_2_final"] = {"error": str(e)}
    return context


PIPELINE_STEPS = [
    step_extract_text,
    step_detect_document_types,
    step_extract_damages,
    step_analyze_damage_sources,
    step_question_1_gpt_analysis,
    step_damage_validation_layer,
    step_vision_analysis,
    step_match_text_and_photo_damages,
    step_extract_accident_context,
    step_question_2_damage_matching,
    step_question_2_final_summary,
]


def process_case_sync(db: Session, case_id: int) -> None:
    """
    Запускает pipeline обработки дела: QUEUED → PROCESSING → DONE/FAILED.
    Каждый шаг — отдельная функция; добавление этапов через PIPELINE_STEPS.
    """
    logger.info(f"[case_id={case_id}] Начало обработки дела")
    case = db.get(Case, case_id)
    if not case:
        logger.warning(f"[case_id={case_id}] Дело не найдено в БД")
        return

    previous_damage_snapshot: dict[str, Any] | None = None
    snap = getattr(case, "damage_analysis_snapshot", None)
    if isinstance(snap, dict):
        previous_damage_snapshot = dict(snap)

    try:
        case.status = "PROCESSING"
        case.progress = 5
        case.error_message = None
        db.commit()

        docs = db.execute(
            select(Document).where(Document.case_id == case_id)
        ).scalars().all()

        if not docs:
            logger.warning(f"[case_id={case_id}] Нет документов в деле")
            case.status = "FAILED"
            case.progress = 0
            case.error_message = "Нет документов в деле. Сначала загрузите файлы."
            db.commit()
            return

        case.progress = 15
        for doc in docs:
            doc.status = "processing"
            doc.error_message = None
        db.commit()

        context: dict[str, Any] = {
            "db": db,
            "case_id": case_id,
            "case": case,
            "documents": docs,
            "text_results": None,
            "damages_result": None,
            "result_json": {},
        }

        progress_map = {
            "step_extract_text": 40,
            "step_detect_document_types": 60,
            "step_extract_damages": 70,
            "step_analyze_damage_sources": 85,
            "step_question_1_gpt_analysis": 90,
            "step_damage_validation_layer": 93,
            "step_vision_analysis": 95,
            "step_match_text_and_photo_damages": 96,
            "step_extract_accident_context": 97,
            "step_question_2_damage_matching": 98,
            "step_question_2_final_summary": 99,
        }
        for step in PIPELINE_STEPS:
            context = step(context)
            step_name = getattr(step, "__name__", "")
            progress = progress_map.get(step_name)
            if progress is not None:
                context["case"].progress = progress
                db.commit()

        case = context["case"]
        case.result_json = context.get("result_json") or {}
        dm_summary = (context.get("damages_result") or {}).get("summary") or {}
        damages_count = dm_summary.get("count", 0)
        extraction_mode = dm_summary.get("extraction_mode", "")
        q1 = (case.result_json.get("question_1_analysis") or {}).get("summary") or {}
        unique = q1.get("total_unique_damages", 0)

        raw_count = int(damages_count or 0)
        dt_rows = (case.result_json.get("damage_table") or {}).get("rows") or []
        if raw_count == 0 and isinstance(dt_rows, list) and dt_rows:
            raw_count = len(dt_rows)
        unique_count = int(unique or 0)
        export_preview = build_export_damage_rows(case.result_json)
        final_count = len(export_preview)
        rj_stats = dict(case.result_json)
        try:
            enrich_photo_export_metadata(rj_stats)
        except Exception as e:
            logger.exception("[case_id=%s] enrich_photo_export_metadata: %s", case_id, e)
        damage_metrics = compute_damage_metrics(rj_stats)
        rj_stats.update(damage_metrics)
        dc = damage_metrics["damage_counts"]
        rj_stats.pop("question_1_gpt_trace", None)
        export_branch = str(dc.get("export_source_branch") or "")
        if export_branch == "question_1_gpt":
            _tr = (rj_stats.get("question_1_gpt") or {}).get("trace")
            if isinstance(_tr, dict):
                rj_stats["question_1_gpt_trace"] = _tr
        raw_ex = int(dc.get("extracted_raw_count") or dc.get("raw_extracted_count") or 0)
        exp_ct = int(dc.get("exported_table_count") or dc.get("final_docx_count") or 0)
        rj_stats["damage_export_summary"] = {
            "extracted_raw_count": raw_ex,
            "exported_table_count": exp_ct,
            "export_source": export_branch,
            "export_source_label_ru": _export_source_label_ru(export_branch),
            "count_mismatch_note": (
                _GPT_MISMATCH_DETAIL_FOR_UI
                if _gpt_count_mismatch(exp_ct, raw_ex, export_branch)
                else None
            ),
        }
        numbered_export = assign_row_numbers_export_rows(export_preview)
        rj_stats["export_damage_table"] = [
            {
                "row_no": r["row_no"],
                "part_name": r.get("part_name"),
                "damage_description": r.get("damage_description"),
                "expert_comment": r.get("expert_comment"),
                "source_note": _collect_primenenie_note_for_export_row(r, rj_stats),
            }
            for r in numbered_export
        ]
        logger.info(
            "[case_id=%s] Damage pipeline audit: raw_extracted=%s normalized_after_q1_merge=%s "
            "q1_merge_drops=%s export_branch=%s export_candidates=%s export_drops=%s "
            "final_docx=%s drop_reasons=%s",
            case_id,
            dc.get("raw_extracted_count"),
            dc.get("normalized_count"),
            dc.get("question_1_merge_drop_count"),
            dc.get("export_source_branch"),
            dc.get("export_candidates_before_filter"),
            dc.get("dropped_at_export_filters"),
            dc.get("final_docx_count"),
            dc.get("drop_reasons"),
        )
        rj_stats["damage_export_stats"] = {
            "raw_extracted_count": dc["raw_extracted_count"],
            "unique_after_question_1_analysis": dc["normalized_count"],
            "final_docx_table_row_count": dc["final_docx_count"],
        }

        doc_fingerprint = build_document_set_fingerprint(docs)
        reanalysis_block = compute_reanalysis_diff_block(
            previous_snapshot=previous_damage_snapshot,
            new_fingerprint=doc_fingerprint,
            new_result_json=rj_stats,
            new_export_rows=export_preview,
        )
        if reanalysis_block:
            rj_stats["reanalysis_diff"] = reanalysis_block
            logger.info(
                "[case_id=%s] Повторный анализ того же комплекта: таблица изменилась — "
                "prev_rows=%s current_rows=%s removed=%s merged_groups=%s match_mode=%s codes=%s",
                case_id,
                reanalysis_block.get("previous_rows_count"),
                reanalysis_block.get("current_rows_count"),
                len(reanalysis_block.get("removed_rows") or []),
                len(reanalysis_block.get("merged_rows") or []),
                reanalysis_block.get("document_set_match_mode"),
                reanalysis_block.get("reason_code_counts"),
            )
        else:
            rj_stats.pop("reanalysis_diff", None)
            logger.info(
                "[case_id=%s] reanalysis_diff: не показываем (первый прогон, другой комплект файлов "
                "или итоговая таблица совпадает с предыдущей)",
                case_id,
            )

        case.damage_analysis_snapshot = make_damage_analysis_snapshot(
            fingerprint=doc_fingerprint,
            export_rows=export_preview,
            result_json=rj_stats,
            timestamp_iso=datetime.now(timezone.utc).isoformat(),
        )
        flag_modified(case, "damage_analysis_snapshot")

        case.result_json = rj_stats
        flag_modified(case, "result_json")

        mode_part = (
            f"; режим извлечения повреждений: {extraction_mode}" if extraction_mode else ""
        )
        zero_note = ""
        if damages_count == 0:
            rj = case.result_json or {}
            if needs_zero_damage_emphasis(rj):
                zero_note = (
                    "; ПОВРЕЖДЕНИЯ НЕ ИЗВЛЕЧЕНЫ при наличии источников (damage_sources / заключение / акт / "
                    "калькуляция) — см. result_json.damage_table.warnings и логи [damage_extract] "
                    "(якорь таблицы, narrative-fallback, OCR)"
                )
            elif _all_classified_documents_are_archives(rj):
                zero_note = (
                    "; все загруженные файлы — архивы (ZIP/RAR/7z): текст из них не извлекается "
                    "(архивы не распаковываются). Распакуйте материалы и добавьте в дело заключение, акт и т.д. "
                    "отдельными файлами PDF или DOCX; OCR (Poppler/Tesseract) нужен только для сканов в PDF"
                )
            else:
                zero_note = (
                    "; повреждения не извлечены автоматически — проверьте OCR (Poppler/Tesseract), "
                    "тип документов и при необходимости повторите анализ"
                )
        _lbl = _export_source_label_ru(export_branch)
        summary_lines = [
            "Краткий итог по повреждениям: исходных строк (извлечение): "
            f"{raw_ex}; в итоговой таблице вопроса 1 (как в DOCX): {exp_ct}; "
            f"источник таблицы: {_lbl}.",
        ]
        if _gpt_count_mismatch(exp_ct, raw_ex, export_branch):
            summary_lines.append(_GPT_MISMATCH_SHORT_FOR_RESULT_SUMMARY)
        tail_bits = [b for b in (mode_part, zero_note) if b]
        if tail_bits:
            summary_lines.append("".join(tail_bits).lstrip().lstrip(";").strip())
        case.result_summary = "\n".join(summary_lines)
        case.progress = 100
        case.status = "DONE"
        case.error_message = None
        db.commit()
        db.refresh(case)

        # DOCX: отдельно файл вопросов 1–2 и полный отчёт. Ошибки сохранения не откатывают DONE.
        logger.info(f"[case_id={case_id}] Генерация DOCX (вопросы 1–2 и полный отчёт)")
        questions_path: str | None = None
        full_path: str | None = None
        docx_errors: list[str] = []
        try:
            questions_path = generate_questions_conclusion_docx(case)
            logger.info(
                "[case_id=%s] Сохранён отдельный DOCX с ответами по вопросам 1–2: %s",
                case_id,
                questions_path,
            )
        except Exception as q_exc:
            logger.exception(
                "[case_id=%s] Не удалось сохранить DOCX с ответами по вопросам 1–2: %s",
                case_id,
                q_exc,
            )
            docx_errors.append(f"вопросы 1–2: {q_exc}")
        try:
            full_path = generate_expert_docx(case)
            logger.info(
                "[case_id=%s] Сохранён полный DOCX: %s",
                case_id,
                full_path,
            )
        except Exception as f_exc:
            logger.exception(
                "[case_id=%s] Не удалось сохранить полный DOCX: %s", case_id, f_exc
            )
            docx_errors.append(f"полный отчёт: {f_exc}")

        case.result_questions_docx_path = questions_path
        case.result_docx_path = full_path
        if docx_errors:
            note = " | Ошибка сохранения Word: " + "; ".join(docx_errors)
            case.result_summary = (case.result_summary or "") + note
        db.commit()
        logger.info(f"[case_id={case_id}] Обработка дела завершена успешно")

    except Exception as e:
        logger.error(f"[case_id={case_id}] Ошибка обработки: {e}")
        db.rollback()
        case = db.get(Case, case_id)
        if case:
            case.status = "FAILED"
            case.progress = 0
            case.error_message = f"Ошибка обработки: {e}"
            db.commit()
        failed_docs = db.execute(
            select(Document).where(
                Document.case_id == case_id,
                Document.status == "processing",
            )
        ).scalars().all()
        for doc in failed_docs:
            doc.status = "error"
            doc.error_message = str(e)
        try:
            db.commit()
        except Exception:
            pass
