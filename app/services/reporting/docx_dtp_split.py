"""
Разделение повреждений для DOCX: относимые к ДТП / не относимые; сбор имён файлов-фото как доказательств.
Только реальные filename из text_photo_matching (matched_photo_documents), без выдумывания.
"""

from __future__ import annotations

import re
from typing import Any

from app.services.parsing.photo_export_enrich import (
    probable_relation_to_accident,
    _filenames_from_matched_docs,
)
from app.services.parsing.text_photo_matching import lookup_text_photo_row
from app.services.reporting.docx_expert_style import infer_damage_recency, strip_expert_banned_phrases

_FALSE_EXTRA = re.compile(
    r"коррози|ржавчин|износ|старый|вне\s+зоны|не\s+связан|не\s+относит|давни",
    re.IGNORECASE,
)


def classify_export_row_related_to_dtp(row_data: dict[str, Any], result_json: dict[str, Any]) -> bool:
    """
    True — строка идёт в блок 1 (таблица по ДТП).
    False — блок 2.
    """
    ac = result_json.get("accident_context") if isinstance(result_json.get("accident_context"), dict) else {}
    part = str(row_data.get("part_name") or "").strip()
    desc = str(row_data.get("damage_description") or "").strip()
    syn: dict[str, Any] = {
        "part": part,
        "comment": desc,
        "damage_type": "",
        "vehicle_side": "",
    }
    pr = probable_relation_to_accident(syn, ac)
    if pr is False:
        return False
    if pr is True:
        return True
    blob = f"{part} {desc}".lower()
    if _FALSE_EXTRA.search(blob):
        return False
    return True


def collect_row_photo_filenames_evidence(row_data: dict[str, Any], result_json: dict[str, Any]) -> list[str]:
    """
    Имена файлов снимков, на которых основан вывод по строке (только при уверенном сопоставлении TPM).
    Пустой список — в документе выводится «фото отсутствуют».
    """
    tpm = result_json.get("text_photo_matching") or {}
    if not isinstance(tpm, dict):
        return []
    part = str(row_data.get("part_name") or "").strip()
    desc = str(
        row_data.get("damage_description_raw_for_match")
        or row_data.get("_damage_description_raw")
        or row_data.get("damage_description")
        or ""
    ).strip()
    mrow = lookup_text_photo_row(part, desc, tpm)
    if not isinstance(mrow, dict) or not mrow:
        return []
    st = str(mrow.get("match_status") or "")
    if st not in ("visual_match", "partial_match"):
        return []
    if float(mrow.get("match_confidence") or 0.0) < 0.5:
        return []
    return _filenames_from_matched_docs(mrow.get("matched_photo_documents") or [])


def reason_not_related_export_row(row_data: dict[str, Any], result_json: dict[str, Any]) -> str:
    """Краткая формулировка «Причина» для блока 2: отнесение к ДТП — не относится (без неопределённостей)."""
    part = str(row_data.get("part_name") or "")
    desc = str(row_data.get("damage_description") or "")
    blob = f"{part} {desc}".lower()
    if re.search(r"коррози|ржавчин", blob):
        return "коррозия и признаки длительного существования повреждения; отнесение к данному ДТП не устанавливается"
    if re.search(r"износ|старый|давни", blob):
        return "признаки давнего повреждения; отнесение к данному ДТП не устанавливается"
    if re.search(r"вне\s+зоны|не\s+связан|не\s+относит", blob):
        return "расположение детали или характер повреждения не согласуются с описанием обстоятельств ДТП"
    tpm = result_json.get("text_photo_matching") or {}
    mrow = lookup_text_photo_row(part, desc, tpm if isinstance(tpm, dict) else None)
    if isinstance(mrow, dict) and mrow and str(mrow.get("match_status") or "") == "no_match":
        return "по фотоматериалам сопоставление с описанием воздействия не установлено; повреждение к данному ДТП не относится"
    return "характер повреждения и его расположение на детали не позволяют отнести повреждение к описанным обстоятельствам ДТП"


def recency_label_for_export_row(row_data: dict[str, Any]) -> str:
    desc = str(row_data.get("damage_description") or "")
    rec, _ = infer_damage_recency(desc, "")
    return rec


def relation_label_photo_item(it: dict[str, Any]) -> str:
    from app.services.reporting.docx_expert_style import relation_label_tri_state

    lbl = str(it.get("relation_to_accident_label") or "").strip()
    if lbl:
        return lbl
    return relation_label_tri_state(it.get("probable_relation_to_accident"))


def collect_photo_filenames_photo_only_item(it: dict[str, Any]) -> list[str]:
    """Доказательные снимки для записи только по фото (без галлюцинаций при низкой уверенности)."""
    if float(it.get("confidence") or 0) < 0.5:
        return []
    return _filenames_from_matched_docs(it.get("matched_photo_documents") or [])


def synthetic_export_row_from_photo_item(it: dict[str, Any]) -> dict[str, Any]:
    """Строка в формате экспорта для добавления в таблицу блока 1 (только «фото»)."""
    from app.services.parsing.text_photo_matching import enhance_photo_only_description

    part = str(it.get("part") or "—").strip()
    desc = strip_expert_banned_phrases(enhance_photo_only_description(it))
    imgs = _filenames_from_matched_docs(it.get("matched_photo_documents") or [])
    return {
        "part_name": part[:200],
        "damage_description": desc,
        "expert_comment": "-",
        "source_filename": "",
        "source_filenames": [],
        "archive_member_name": None,
        "document_id": None,
        "_damage_description_raw": str(it.get("comment") or ""),
        "export_photo_filenames": imgs,
    }
