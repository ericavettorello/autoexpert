"""
Источники для строк экспорта повреждений (DOCX «Примечание»): id → filename, сопоставление с question_1_analysis.
"""

from __future__ import annotations

import re
from typing import Any

from app.services.parsing.analyze_damage_sources import (
    _canonical_part_key,
    _description_merge_key,
    _expand_part_abbreviations,
)


def build_document_id_to_filename(result_json: dict[str, Any]) -> dict[int, str]:
    """Сопоставление document_id → filename (сначала классификация, затем text_extraction)."""
    out: dict[int, str] = {}
    dc = result_json.get("document_classification") or {}
    for d in dc.get("documents") or []:
        if not isinstance(d, dict):
            continue
        did = d.get("document_id")
        if did is None:
            continue
        try:
            key = int(did)
        except (TypeError, ValueError):
            continue
        fn = str(d.get("filename") or "").strip()
        if fn:
            out[key] = fn

    te = result_json.get("text_extraction") or {}
    for d in te.get("documents") or []:
        if not isinstance(d, dict):
            continue
        did = d.get("document_id")
        if did is None:
            continue
        try:
            key = int(did)
        except (TypeError, ValueError):
            continue
        if key in out:
            continue
        fn = str(d.get("filename") or "").strip()
        if fn:
            out[key] = fn
    return out


def sources_list_to_filenames(
    sources_obj: Any,
    id_to_fn: dict[int, str],
) -> list[str]:
    out: list[str] = []
    if not isinstance(sources_obj, list):
        return out
    for s in sources_obj:
        if isinstance(s, int):
            try:
                fn = str(id_to_fn.get(int(s), "") or "").strip()
            except (TypeError, ValueError):
                fn = ""
            if fn:
                out.append(fn)
        else:
            xs = str(s).strip() if s else ""
            if xs:
                out.append(xs)
    return out


def _part_token_set(part_display: str) -> set[str]:
    s = _expand_part_abbreviations(part_display)
    return {
        t
        for t in re.split(r"[^\wа-яё]+", s, flags=re.IGNORECASE)
        if len(t) > 1
    }


def part_token_match_score(a: str, b: str) -> float:
    """
    Сходство названий деталей: max(Jaccard, доля пересечения к меньшему множеству токенов).
    """
    ta, tb = _part_token_set(a), _part_token_set(b)
    if not ta or not tb:
        return 0.0
    inter = len(ta & tb)
    if inter == 0:
        return 0.0
    jacc = inter / len(ta | tb)
    cov = inter / min(len(ta), len(tb))
    return max(jacc, cov)


def _nd_primary_description_for_merge(nd: dict[str, Any]) -> str:
    descs = nd.get("descriptions") or []
    if isinstance(descs, list) and descs:
        return str(descs[0] or "").strip()
    return str(nd.get("damage_type") or "").strip()


def _dedupe_filenames(filenames: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for f in filenames:
        t = f.strip()
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def resolve_sources_from_question_1_normalized_list(
    part_name: str,
    damage_description_raw: str,
    nd_list: list[dict[str, Any]],
    id_to_fn: dict[int, str],
) -> list[str]:
    """
    Подбор файлов-источников для строки GPT/экспорта по question_1_analysis.normalized_damages.
    Логика согласована с заполнением «Примечание» в generate_expert_docx.
    """
    if not nd_list:
        return []

    pk = _canonical_part_key(part_name)
    cands: list[dict[str, Any]] = []
    for nd in nd_list:
        if not isinstance(nd, dict):
            continue
        p = str(nd.get("part") or "").strip()
        if _canonical_part_key(p) == pk:
            cands.append(nd)

    if not cands:
        exp_part = str(part_name or "").strip()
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
        return []

    def collect(nd: dict[str, Any]) -> list[str]:
        return sources_list_to_filenames(nd.get("sources"), id_to_fn)

    if len(cands) == 1:
        return _dedupe_filenames(collect(cands[0]))

    dk_e = _description_merge_key(str(damage_description_raw or ""))
    by_dk = [
        nd
        for nd in cands
        if _description_merge_key(_nd_primary_description_for_merge(nd)) == dk_e
    ]
    if len(by_dk) == 1:
        return _dedupe_filenames(collect(by_dk[0]))

    exp_low = str(damage_description_raw or "").strip().lower()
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
        return _dedupe_filenames(collect(fuzzy[0]))

    merged: list[str] = []
    for nd in cands:
        merged.extend(collect(nd))
    return _dedupe_filenames(merged)
