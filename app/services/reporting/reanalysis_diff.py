"""
Сравнение итоговой таблицы повреждений при повторном анализе того же комплекта документов.

Снимок хранится в cases.damage_analysis_snapshot (не в DOCX). result_json.reanalysis_diff —
только если набор файлов совпадает с прошлым прогоном и итоговая таблица изменилась.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.logger import get_logger
from app.services.parsing.analyze_damage_sources import _canonical_part_key

logger = get_logger(__name__)

UI_INTRO_TEXT = (
    "При повторном анализе того же комплекта документов итоговая таблица изменилась. "
    "Ниже приведены строки, которые были исключены или объединены, и причины изменений."
)

_REASON_TEXTS: dict[str, str] = {
    "duplicate_removed": "Строка удалена как дубликат другой записи.",
    "merged_into_other_row": (
        "Строка объединена с другой записью на этапе дедупликации question_1_analysis "
        "(точное совпадение детали и текста описания)."
    ),
    "weak_description_filtered": (
        "Строка отброшена из-за пустого или недостаточного описания после нормализации."
    ),
    "generic_part_filtered": (
        "Строка отброшена: слишком общее наименование детали без однозначного описания повреждения."
    ),
    "invalid_part_name": "Строка отброшена: некорректное или пустое наименование детали.",
    "quality_filter_removed": (
        "Строка отброшена фильтром качества (калькуляция, шум OCR, отсутствие признаков повреждения в тексте)."
    ),
    "normalization_collapsed": (
        "Строка исчезла из-за схлопывания при нормализации в связке с другими записями."
    ),
    "not_confirmed_after_reparse": (
        "Строка не подтвердилась после повторного разбора текста: в новом сыром извлечении нет сопоставимого фрагмента."
    ),
    "unknown_pipeline_change": (
        "Строка отсутствует в новом результате после повторного анализа, точный этап исключения не определён."
    ),
}


def _norm_desc(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())[:600]


def _row_key(part: str, desc: str) -> tuple[str, str]:
    return (_canonical_part_key(part), _norm_desc(desc))


def _sha256_file(path: str) -> str | None:
    try:
        p = Path(path)
        if not p.is_file():
            return None
        h = hashlib.sha256()
        with p.open("rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
        return h.hexdigest()
    except OSError:
        return None


def build_document_set_fingerprint(documents: list[Any]) -> dict[str, Any]:
    """Устойчивый отпечаток комплекта: filename, size, sha256; подпись — SHA-256 от канонического JSON."""
    items: list[dict[str, Any]] = []
    for d in documents:
        fp = str(getattr(d, "file_path", "") or "")
        fn = str(getattr(d, "filename", "") or "")
        size = 0
        try:
            if fp and Path(fp).is_file():
                size = int(Path(fp).stat().st_size)
        except OSError:
            pass
        sha = _sha256_file(fp) if fp else None
        items.append(
            {
                "filename": fn,
                "size_bytes": size,
                "sha256": sha or "",
            }
        )
    items.sort(key=lambda x: (x["filename"].lower(), x["size_bytes"]))
    canonical = json.dumps(items, ensure_ascii=True, sort_keys=True)
    sig = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return {"signature": sig, "files": items, "canonical_json": canonical}


def _file_keys(files: list[dict[str, Any]]) -> set[tuple[str, int, str]]:
    out: set[tuple[str, int, str]] = set()
    for f in files:
        fn = str(f.get("filename") or "").lower()
        sz = int(f.get("size_bytes") or 0)
        h = str(f.get("sha256") or "")
        out.add((fn, sz, h))
    return out


def document_sets_match(
    previous_snapshot: dict[str, Any] | None,
    new_fp: dict[str, Any],
    min_jaccard: float = 0.95,
) -> tuple[bool, str]:
    """
    Точное совпадение подписи или «почти то же»: Jaccard по ключам (filename, size, sha256) >= min_jaccard.
    """
    if not previous_snapshot or not new_fp:
        return False, "no_previous"
    prev_sig = previous_snapshot.get("document_set_signature")
    new_sig = new_fp.get("signature")
    if prev_sig and new_sig and prev_sig == new_sig:
        return True, "exact_signature"
    old_files = previous_snapshot.get("document_files") or []
    new_files = new_fp.get("files") or []
    if not old_files or not new_files:
        return False, "missing_file_lists"
    A = _file_keys(old_files)
    B = _file_keys(new_files)
    inter = len(A & B)
    union = len(A | B)
    if union == 0:
        return False, "empty_union"
    if inter / union >= min_jaccard:
        return True, "jaccard_files"
    return False, "different_files"


def _lean_export_rows(rows: list[dict[str, Any]]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        out.append(
            {
                "part_name": str(r.get("part_name") or "").strip(),
                "damage_description": str(r.get("damage_description") or "").strip(),
            }
        )
    return out


def _lean_raw_damage_rows(result_json: dict[str, Any], limit: int) -> list[dict[str, str]]:
    raw = (result_json.get("damage_table") or {}).get("rows") or []
    out: list[dict[str, str]] = []
    for row in raw[:limit]:
        if not isinstance(row, dict):
            continue
        out.append(
            {
                "part_name": str(row.get("part_name") or "").strip(),
                "damage_description": str(row.get("damage_description") or "").strip(),
            }
        )
    return out


def _lean_normalized_damages(result_json: dict[str, Any], limit: int) -> list[dict[str, Any]]:
    nd = (result_json.get("question_1_analysis") or {}).get("normalized_damages") or []
    if not isinstance(nd, list):
        return []
    slim: list[dict[str, Any]] = []
    for item in nd[:limit]:
        if not isinstance(item, dict):
            continue
        slim.append(
            {
                "part": str(item.get("part") or ""),
                "damage_type": str(item.get("damage_type") or ""),
                "descriptions": item.get("descriptions") if isinstance(item.get("descriptions"), list) else [],
            }
        )
    return slim


def _map_pipeline_drop_to_reason(
    drop_reason: str,
    _stage: str | None,
) -> tuple[str, str]:
    dr = (drop_reason or "").strip().lower()
    if dr == "duplicate":
        return "duplicate_removed", _REASON_TEXTS["duplicate_removed"]
    if dr == "merged_into_other":
        return "merged_into_other_row", _REASON_TEXTS["merged_into_other_row"]
    if dr == "invalid_part":
        return "generic_part_filtered", _REASON_TEXTS["generic_part_filtered"]
    if dr == "empty_description":
        return "weak_description_filtered", _REASON_TEXTS["weak_description_filtered"]
    if dr == "weak_or_noise":
        return "quality_filter_removed", _REASON_TEXTS["quality_filter_removed"]
    return "unknown_pipeline_change", _REASON_TEXTS["unknown_pipeline_change"]


def _find_best_drop_match(
    part_name: str,
    damage_description: str,
    dropped: list[dict[str, Any]],
) -> dict[str, Any] | None:
    pk = _canonical_part_key(part_name)
    dk = _norm_desc(damage_description)
    best: dict[str, Any] | None = None
    best_score = 0
    for d in dropped:
        if not isinstance(d, dict):
            continue
        opn = str(d.get("original_part_name") or "")
        odd = str(d.get("original_damage_description") or "")
        pk2 = _canonical_part_key(opn)
        if pk != pk2:
            continue
        dk2 = _norm_desc(odd)
        if dk == dk2:
            score = 4
        elif dk and dk2 and (dk in dk2 or dk2 in dk):
            score = 3
        elif dk or dk2:
            score = 2
        else:
            score = 1
        if score > best_score:
            best_score = score
            best = d
    return best


def _merge_trace_matches_removed_row(
    part_name: str,
    damage_description: str,
    merge_trace: list[dict[str, Any]],
) -> bool:
    pk = _canonical_part_key(part_name)
    dk = _norm_desc(damage_description)
    for m in merge_trace:
        if not isinstance(m, dict):
            continue
        opn = str(m.get("original_part_name") or "")
        odd = str(m.get("original_damage_description") or "")
        if _canonical_part_key(opn) != pk:
            continue
        if _norm_desc(odd) == dk or (dk and dk in _norm_desc(odd)) or (_norm_desc(odd) and _norm_desc(odd) in dk):
            return True
    return False


def _raw_table_has_near_row(
    result_json: dict[str, Any],
    part_name: str,
    damage_description: str,
) -> bool:
    pk = _canonical_part_key(part_name)
    dk = _norm_desc(damage_description)
    for row in (result_json.get("damage_table") or {}).get("rows") or []:
        if not isinstance(row, dict):
            continue
        p = str(row.get("part_name") or "")
        desc = str(row.get("damage_description") or "")
        if _canonical_part_key(p) != pk:
            continue
        rd = _norm_desc(desc)
        if rd == dk or (dk and (dk in rd or rd in dk)):
            return True
    return False


def _build_merged_rows_section(
    merge_trace: list[dict[str, Any]],
    new_lean_rows: list[dict[str, str]],
    export_branch: str,
) -> list[dict[str, Any]]:
    if export_branch != "question_1_analysis":
        return []
    by_target: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for m in merge_trace:
        if not isinstance(m, dict):
            continue
        try:
            n = int(m.get("merged_into_row_no") or 0)
        except (TypeError, ValueError):
            continue
        if n > 0:
            by_target[n].append(m)
    out: list[dict[str, Any]] = []
    for row_no in sorted(by_target.keys()):
        group = by_target[row_no]
        idx = row_no - 1
        into_row = new_lean_rows[idx] if 0 <= idx < len(new_lean_rows) else None
        out.append(
            {
                "into_row_no": row_no,
                "into_part_name": (into_row or {}).get("part_name") or "",
                "into_damage_description": (into_row or {}).get("damage_description") or "",
                "from_rows": [
                    {
                        "part_name": str(x.get("original_part_name") or ""),
                        "damage_description": str(x.get("original_damage_description") or ""),
                    }
                    for x in group
                ],
                "reason_code": "merged_into_other_row",
                "reason_text": _REASON_TEXTS["merged_into_other_row"],
            }
        )
    return out


def compute_reanalysis_diff_block(
    *,
    previous_snapshot: dict[str, Any] | None,
    new_fingerprint: dict[str, Any],
    new_result_json: dict[str, Any],
    new_export_rows: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """
    Возвращает блок для result_json или None, если показывать нечего (первый прогон, другой комплект, нет изменений).
    """
    same, match_mode = document_sets_match(previous_snapshot, new_fingerprint)
    if not same or not previous_snapshot:
        return None

    old_rows = previous_snapshot.get("final_export_rows") or []
    if not isinstance(old_rows, list):
        old_rows = []
    new_lean = _lean_export_rows(new_export_rows)

    old_keys = {_row_key(r.get("part_name", ""), r.get("damage_description", "")) for r in old_rows}
    new_keys = {_row_key(r.get("part_name", ""), r.get("damage_description", "")) for r in new_lean}

    if old_keys == new_keys:
        return None

    dropped = list(new_result_json.get("dropped_damage_rows") or [])
    if not all(isinstance(x, dict) for x in dropped):
        dropped = [x for x in dropped if isinstance(x, dict)]

    q1a = new_result_json.get("question_1_analysis") or {}
    merge_trace = list(q1a.get("merge_drop_trace") or []) if isinstance(q1a, dict) else []
    merge_trace = [x for x in merge_trace if isinstance(x, dict)]

    dc = new_result_json.get("damage_counts") or {}
    export_branch = str(dc.get("export_source_branch") or "")

    removed_rows: list[dict[str, Any]] = []
    reason_codes_count: dict[str, int] = defaultdict(int)

    for r in old_rows:
        if not isinstance(r, dict):
            continue
        pn = str(r.get("part_name") or "")
        dd = str(r.get("damage_description") or "")
        k = _row_key(pn, dd)
        if k in new_keys:
            continue

        code = "unknown_pipeline_change"
        text = _REASON_TEXTS["unknown_pipeline_change"]

        match_drop = _find_best_drop_match(pn, dd, dropped)
        if match_drop:
            code, text = _map_pipeline_drop_to_reason(
                str(match_drop.get("drop_reason") or ""),
                str(match_drop.get("stage") or ""),
            )
        elif _merge_trace_matches_removed_row(pn, dd, merge_trace):
            code, text = "merged_into_other_row", _REASON_TEXTS["merged_into_other_row"]
        elif not _raw_table_has_near_row(new_result_json, pn, dd):
            code, text = "not_confirmed_after_reparse", _REASON_TEXTS["not_confirmed_after_reparse"]
        else:
            prev_branch = str(previous_snapshot.get("export_source_branch") or "")
            if prev_branch and export_branch and prev_branch != export_branch:
                code, text = "unknown_pipeline_change", _REASON_TEXTS["unknown_pipeline_change"]

        reason_codes_count[code] += 1
        removed_rows.append(
            {
                "part_name": pn,
                "damage_description": dd,
                "reason_code": code,
                "reason_text": text,
            }
        )

    merged_rows = _build_merged_rows_section(merge_trace, new_lean, export_branch)

    duplicate_rows = [x for x in removed_rows if x.get("reason_code") == "duplicate_removed"]
    filtered_rows = [
        x
        for x in removed_rows
        if x.get("reason_code")
        in (
            "weak_description_filtered",
            "quality_filter_removed",
            "normalization_collapsed",
        )
    ]
    invalid_rows = [
        x
        for x in removed_rows
        if x.get("reason_code") in ("generic_part_filtered", "invalid_part_name")
    ]

    notes: list[str] = []
    prev_branch = str(previous_snapshot.get("export_source_branch") or "")
    if prev_branch and export_branch and prev_branch != export_branch:
        notes.append(
            f"Ветка источника таблицы DOCX изменилась: было «{prev_branch}», стало «{export_branch}»; "
            "интерпретация отличий менее однозначна."
        )
    if match_mode == "jaccard_files":
        notes.append(
            "Комплект файлов совпал не по полной подписи, а по порогу сходства (Jaccard ≥ 0.95); возможны мелкие отличия в наборе."
        )

    merged_groups = len(merged_rows)
    removed_n = len(removed_rows)

    logger.info(
        "[reanalysis_diff] same_document_set=%s match_mode=%s previous_rows=%s current_rows=%s "
        "removed=%s merged_groups=%s reason_codes=%s",
        True,
        match_mode,
        len(old_rows),
        len(new_lean),
        removed_n,
        merged_groups,
        dict(reason_codes_count),
    )

    return {
        "is_repeat_analysis": True,
        "same_document_set": True,
        "document_set_match_mode": match_mode,
        "previous_rows_count": len(old_rows),
        "current_rows_count": len(new_lean),
        "previous_export_branch": prev_branch or None,
        "current_export_branch": export_branch or None,
        "ui_intro_text": UI_INTRO_TEXT,
        "removed_rows": removed_rows,
        "merged_rows": merged_rows,
        "duplicate_rows": duplicate_rows,
        "filtered_rows": filtered_rows,
        "invalid_rows": invalid_rows,
        "notes": notes,
        "reason_code_counts": dict(sorted(reason_codes_count.items())),
    }


def make_damage_analysis_snapshot(
    *,
    fingerprint: dict[str, Any],
    export_rows: list[dict[str, Any]],
    result_json: dict[str, Any],
    timestamp_iso: str | None = None,
) -> dict[str, Any]:
    """Снимок для следующего сравнения (после успешного DONE)."""
    ts = timestamp_iso or datetime.now(timezone.utc).isoformat()
    dc = result_json.get("damage_counts") or {}
    if not isinstance(dc, dict):
        dc = {}
    return {
        "document_set_signature": fingerprint.get("signature"),
        "document_files": fingerprint.get("files") or [],
        "saved_at": ts,
        "raw_extracted_count": dc.get("raw_extracted_count"),
        "normalized_count": dc.get("normalized_count"),
        "final_docx_count": dc.get("final_docx_count"),
        "export_source_branch": dc.get("export_source_branch"),
        "damage_counts": dc,
        "final_export_rows": _lean_export_rows(export_rows),
        "damage_table_rows_sample": _lean_raw_damage_rows(result_json, 250),
        "normalized_damages_sample": _lean_normalized_damages(result_json, 120),
    }
