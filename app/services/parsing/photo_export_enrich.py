"""
Обогащение метаданных для экспорта DOCX и result_json после извлечения accident_context.

Заполняет photo_matches и additional_photo_damages (связь с ДТП — эвристика, без LLM).
"""

from __future__ import annotations

import re
from typing import Any

from app.services.parsing.analyze_damage_sources import (
    _canonical_part_key,
    _description_merge_key,
)
from app.services.reporting.docx_expert_style import (
    build_dtp_relation_basis,
    infer_damage_recency,
    relation_label_tri_state,
)
from app.services.parsing.text_photo_matching import _clean


def _filenames_from_matched_docs(docs: list[dict[str, Any]]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for d in docs or []:
        if not isinstance(d, dict):
            continue
        fn = str(d.get("filename") or "").strip()
        if fn and fn not in seen:
            seen.add(fn)
            out.append(fn)
    return out


def _side_tokens_from_ac(ac: dict[str, Any]) -> set[str]:
    sides: set[str] = set()
    for s in ac.get("mentioned_sides") or []:
        if isinstance(s, str) and s.strip():
            sides.add(s.strip().lower())
    iz = str(ac.get("impact_zone") or "").lower()
    for w in ("левая", "левая сторона", "лев"):
        if w in iz:
            sides.add("левая")
    for w in ("правая", "прав"):
        if w in iz:
            sides.add("правая")
    for w in ("перед", "передн"):
        if w in iz:
            sides.add("передняя")
    for w in ("зад", "задн"):
        if w in iz:
            sides.add("задняя")
    return sides


_FALSE_REL = re.compile(
    r"коррози|ржавчин|износ|старый\s+дефект|вне\s+зоны|не\s+связан|не\s+относит",
    re.IGNORECASE,
)
_TRUE_DAMAGE = re.compile(
    r"вмятин|деформац|царапин|скол|трещин|разрыв|удар|столкновен",
    re.IGNORECASE,
)


def probable_relation_to_accident(
    finding: dict[str, Any],
    accident_context: dict[str, Any] | None,
) -> bool | None:
    """
    True / False / None (undetermined).
    None сериализуется в JSON как null.
    """
    com = str(finding.get("comment") or "")
    dt = str(finding.get("damage_type") or "").lower().strip()
    vs = str(finding.get("vehicle_side") or "").strip().lower()
    blob = f"{com} {dt}".lower()

    if _FALSE_REL.search(blob):
        return False

    ac = accident_context if isinstance(accident_context, dict) else {}
    sides_hit = _side_tokens_from_ac(ac)
    if sides_hit and vs not in ("неопределено", ""):
        if vs not in sides_hit:
            # мягкое: не обнуляем, если типичное механическое повреждение
            if not _TRUE_DAMAGE.search(blob):
                return None

    if dt in ("потертость", "неопределено") and not _TRUE_DAMAGE.search(blob):
        return None

    if _TRUE_DAMAGE.search(blob):
        return True

    if dt in ("вмятина", "царапина", "скол", "трещина", "деформация", "разрыв"):
        return True

    return None


def enrich_photo_export_metadata(result_json: dict[str, Any]) -> None:
    """
    Дополняет result_json полями photo_matches и additional_photo_damages
    (после того как заполнены text_photo_matching и accident_context).
    """
    tpm = result_json.get("text_photo_matching") or {}
    rows = tpm.get("rows") or []
    ac = result_json.get("accident_context") or {}

    photo_matches: list[dict[str, Any]] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        part = str(r.get("part") or "")
        desc = _clean_desc_row(r)
        dk = r.get("_desc_key")
        pk = r.get("_part_key")
        if not dk:
            dk = _description_merge_key(desc)
        if not pk:
            pk = _canonical_part_key(part)
        md = r.get("matched_photo_documents") or []
        photo_matches.append(
            {
                "damage_id": f"{pk}|{dk}",
                "matched_images": _filenames_from_matched_docs(
                    md if isinstance(md, list) else []
                ),
                "confidence": float(r.get("match_confidence") or 0.0),
            }
        )

    result_json["photo_matches"] = photo_matches

    additional: list[dict[str, Any]] = []
    for raw in tpm.get("photo_only_findings") or []:
        if not isinstance(raw, dict):
            continue
        rel = probable_relation_to_accident(raw, ac)
        rel_label = relation_label_tri_state(rel)
        com = str(raw.get("comment") or "").strip()
        dt = str(raw.get("damage_type") or "").strip()
        rec, rec_basis = infer_damage_recency(com, dt)
        dtp_basis = build_dtp_relation_basis(raw, ac if isinstance(ac, dict) else {}, rel_label)
        imgs = _filenames_from_matched_docs(raw.get("matched_photo_documents") or [])
        desc_full = com
        additional.append(
            {
                "part": str(raw.get("part") or ""),
                "description": desc_full,
                "images": imgs,
                "probable_relation_to_accident": rel,
                "relation_to_accident_label": rel_label,
                "damage_recency": rec,
                "recency_basis_ru": rec_basis,
                "dtp_relation_basis_ru": dtp_basis,
                "vehicle_side": raw.get("vehicle_side"),
                "damage_type": raw.get("damage_type"),
                "confidence": raw.get("confidence"),
                "matched_photo_documents": raw.get("matched_photo_documents") or [],
            }
        )

    result_json["additional_photo_damages"] = additional


def _clean_desc_row(r: dict[str, Any]) -> str:
    return _clean(
        f'{r.get("damage_type_text") or ""} {r.get("description_text") or ""}'.strip()
    )
