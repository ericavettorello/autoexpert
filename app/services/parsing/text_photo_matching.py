"""
Слой сопоставления повреждений из текстовых материалов с находками по фотографиям.

Rule-based: без LLM; результат для result_json['text_photo_matching'] и клиентских формулировок в DOCX.
"""

from __future__ import annotations

import re
from typing import Any

from app.services.parsing.analyze_damage_sources import (
    _canonical_part_key,
    _description_merge_key,
    _expand_part_abbreviations,
)
from app.services.llm.vision_damage_analysis import (
    MSG_ARCHIVE_NOT_ANALYZED,
    MSG_NO_IMAGES_IN_ARCHIVES,
)
from app.services.parsing.photo_filename_metadata import parse_photo_filename_metadata

# Дубль критериев vision (без импорта vision_damage_analysis → PIL).
_GENERIC_PART_TOKENS_LOCAL: frozenset[str] = frozenset(
    {
        "кузов",
        "автомобиль",
        "машина",
        "авто",
        "тс",
        "транспорт",
        "транспортное",
        "средство",
        "часть",
        "деталь",
        "элемент",
        "vehicle",
        "body",
        "car",
    }
)


def _part_tokens_generic(part: str) -> set[str]:
    s = re.sub(r"[^\wа-яё]+", " ", part.lower(), flags=re.IGNORECASE)
    return {t for t in s.split() if len(t) > 1}


def _is_too_generic_part_local(part: str) -> bool:
    pl = part.strip().lower()
    if len(pl) < 2:
        return True
    if pl.rstrip(".") in {
        "кузов",
        "автомобиль",
        "машина",
        "авто",
        "тс",
        "часть",
        "деталь",
        "транспортное средство",
    }:
        return True
    tokens = _part_tokens_generic(part)
    if not tokens:
        return True
    if tokens <= _GENERIC_PART_TOKENS_LOCAL:
        return True
    return False

# --- пороги ---
_PHOTO_ONLY_MIN_CONFIDENCE = 0.70
_COMMENT_MIN_FOR_PHOTO_ONLY = 8
_STATUS_VISUAL = 0.75
_STATUS_PARTIAL = 0.45
_STATUS_NO = 0.20

def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


def _part_tokens(part: str) -> set[str]:
    s = re.sub(r"[^\wа-яё]+", " ", part.lower(), flags=re.IGNORECASE)
    return {t for t in s.split() if len(t) > 1}


def normalize_vehicle_zone(part: str) -> dict[str, Any]:
    """
    Нормализация зоны детали для сопоставления с vision.
    Возвращает canonical_part (нормализованная строка), side, area_group.
    """
    raw = _clean(part)
    exp = _expand_part_abbreviations(raw)
    low = exp.lower()

    has_left = bool(re.search(r"\bлев\w*", low))
    has_right = bool(re.search(r"\bправ\w*", low))
    has_front = bool(re.search(r"\bпередн", low)) or "капот" in low
    has_rear = bool(re.search(r"\bзадн", low)) or "багажник" in low

    side = "неопределено"
    if has_left and not has_right:
        side = "левая"
    elif has_right and not has_left:
        side = "правая"
    elif has_front and not (has_left or has_right):
        side = "передняя"
    elif has_rear and not (has_left or has_right):
        side = "задняя"
    elif has_front and has_left:
        side = "левая"
    elif has_front and has_right:
        side = "правая"
    elif has_rear and has_left:
        side = "левая"
    elif has_rear and has_right:
        side = "правая"

    area_group = "general"
    if "капот" in low:
        area_group = "front_upper"
    elif "бампер" in low:
        area_group = "rear_center" if has_rear and not has_front else "front_center"
    elif "крыло" in low or "арк" in low:
        if has_front and has_left:
            area_group = "front_left_side"
        elif has_front and has_right:
            area_group = "front_right_side"
        elif has_rear and has_left:
            area_group = "rear_left_side"
        elif has_rear and has_right:
            area_group = "rear_right_side"
        elif has_front:
            area_group = "front_side"
        elif has_rear:
            area_group = "rear_side"
    elif "подкрылок" in low or "подкрыл" in low:
        if has_front and has_left:
            area_group = "front_left_inner"
        elif has_front and has_right:
            area_group = "front_right_inner"
        elif has_rear and has_left:
            area_group = "rear_left_inner"
        elif has_rear and has_right:
            area_group = "rear_right_inner"
        else:
            area_group = "wheel_arch_inner"
    elif "дверь" in low:
        area_group = "door_panel"
    elif "порог" in low:
        area_group = "side_sill"
    elif "стекло" in low:
        area_group = "glass_zone"

    return {
        "canonical_part": exp,
        "side": side,
        "area_group": area_group,
    }


def normalize_vision_finding(finding: dict[str, Any]) -> dict[str, Any]:
    """Приводит finding + метадокумент к тем же полям, что normalize_vehicle_zone (+ исходные поля)."""
    part = str(finding.get("part") or "")
    base = normalize_vehicle_zone(part)
    vs = str(finding.get("vehicle_side") or "").strip().lower()
    if vs in ("левая", "правая", "передняя", "задняя"):
        base = {**base, "side": vs}
    base["damage_type"] = str(finding.get("damage_type") or "").strip().lower()
    base["confidence"] = float(finding.get("confidence") or 0.0)
    return base


_VISION_TO_TEXT_TYPE = {
    "царапина": ("царапин", "царапина"),
    "вмятина": ("вмятин", "вмятина"),
    "разрыв": ("разрыв", "разрыва"),
    "скол": ("скол", "сколы"),
    "деформация": ("деформац", "деформация"),
    "трещина": ("трещин", "трещина"),
    "потертость": ("потерт", "потёрт"),
    "неопределено": (),
}


def _text_damage_blob(td: dict[str, Any]) -> str:
    dt = _clean(str(td.get("damage_type") or ""))
    ds = _clean(str(td.get("description") or ""))
    return f"{dt} {ds}".lower().strip()


def _damage_type_match(text_blob: str, vision_type: str) -> bool:
    if vision_type == "неопределено":
        return False
    for vt, needles in _VISION_TO_TEXT_TYPE.items():
        if vt != vision_type:
            continue
        return any(n in text_blob for n in needles) if needles else False
    return False


def _effective_photo_filename_for_meta(photo_finding: dict[str, Any]) -> str:
    arch = str(photo_finding.get("archive_member_name") or "").strip()
    if arch:
        return arch
    return str(photo_finding.get("filename") or "").strip()


def _text_damage_zone_fe(text_damage: dict[str, Any]) -> str | None:
    """front|rear по тексту повреждения (для бонуса из имени файла)."""
    blob = (
        _clean(str(text_damage.get("part") or "")) + " " + _text_damage_blob(text_damage)
    ).lower()
    has_front = bool(re.search(r"\bпередн|\bперед\b|капот|лобовое", blob))
    has_rear = bool(re.search(r"\bзадн|\bзад\b|багажник|задка", blob))
    if has_front and has_rear:
        return None
    if has_front:
        return "front"
    if has_rear:
        return "rear"
    return None


def _filename_part_matches_text_detail(detected: str, text_damage: dict[str, Any]) -> bool:
    part_l = _clean(str(text_damage.get("part") or "")).lower()
    blob = _text_damage_blob(text_damage)
    if not detected:
        return False
    if detected in part_l or detected in blob:
        return True
    for tok in _part_tokens(str(text_damage.get("part") or "")):
        if len(tok) > 2 and (detected in tok or tok in detected):
            return True
    return False


def _filename_match_bonuses(
    text_damage: dict[str, Any],
    tz: dict[str, Any],
    meta: dict[str, Any],
) -> tuple[float, bool, list[str]]:
    """
    +0.30 деталь в имени ↔ текст; +0.20 сторона; +0.10 зона.
    При противоречии имени файла и текста по стороне/зоне — без бонусов.
    """
    if not meta.get("use_for_matching"):
        return 0.0, False, []

    txt_zone = _text_damage_zone_fe(text_damage)
    if meta.get("side") and tz["side"] != "неопределено" and meta["side"] != tz["side"]:
        return 0.0, False, []
    if meta.get("zone") and txt_zone and meta["zone"] != txt_zone:
        return 0.0, False, []

    bonus = 0.0
    reasons: list[str] = []
    dp = meta.get("detected_part")
    if dp and _filename_part_matches_text_detail(str(dp), text_damage):
        bonus += 0.30
        reasons.append("filename_part")

    ms = meta.get("side")
    if ms and tz["side"] != "неопределено" and ms == tz["side"]:
        bonus += 0.20
        reasons.append("filename_side")
    elif ms and tz["side"] == "неопределено":
        # нет однозначной стороны в тексте — не начисляем «совпадение стороны»
        pass

    mz = meta.get("zone")
    if mz and txt_zone and mz == txt_zone:
        bonus += 0.10
        reasons.append("filename_zone")

    matched = bonus > 0.0
    return round(min(0.60, bonus), 4), matched, reasons


def _area_compatible(tz: dict[str, Any], pz: dict[str, Any]) -> bool:
    if tz["area_group"] == pz["area_group"]:
        return True
    ag_t, ag_p = tz["area_group"], pz["area_group"]
    if ag_t.startswith("front_") and ag_p.startswith("front_"):
        return True
    if ag_t.startswith("rear_") and ag_p.startswith("rear_"):
        return True
    return False


def score_text_photo_match(text_damage: dict[str, Any], photo_finding: dict[str, Any]) -> dict[str, Any]:
    """
    Шкала: сторона 0.40, зона/деталь 0.30, тип 0.20, прямое попадание в comment 0.10.
    Противоречие по стороне (обе определены и различаются) — сильное снижение.
    """
    tz = normalize_vehicle_zone(str(text_damage.get("part") or ""))
    pz = normalize_vision_finding(photo_finding)
    text_blob = _text_damage_blob(text_damage)
    reason_parts: list[str] = []

    ts, ps = tz["side"], pz["side"]
    matched_side = False
    if ts != "неопределено" and ps != "неопределено" and ts != ps:
        return {
            "score": 0.12,
            "score_base": 0.12,
            "filename_bonus": 0.0,
            "matched_by_filename": False,
            "filename_meta": None,
            "matched_side": False,
            "matched_area": False,
            "matched_damage_type": False,
            "reason": "противоречие по стороне ТС",
        }
    if ts != "неопределено" and ps != "неопределено" and ts == ps:
        side_score = 0.40
        matched_side = True
        reason_parts.append("сторона")
    elif ts == "неопределено" and ps == "неопределено":
        side_score = 0.0
    else:
        side_score = 0.20
        matched_side = True
        reason_parts.append("сторона_частично")

    tt = _part_tokens(tz["canonical_part"])
    pt = _part_tokens(pz["canonical_part"])
    overlap = len(tt & pt) / max(1, len(tt | pt))
    area_ok = _area_compatible(tz, pz)
    if (overlap >= 0.25 or area_ok) and (overlap > 0 or area_ok):
        area_score = 0.30
        matched_area = overlap >= 0.35 or (area_ok and overlap >= 0.15)
        reason_parts.append("зона/деталь")
    else:
        area_score = 0.10 if overlap > 0 else 0.0
        matched_area = False

    vdt = pz.get("damage_type") or "неопределено"
    if _damage_type_match(text_blob, vdt):
        type_score = 0.20
        matched_dtype = True
        reason_parts.append("тип")
    elif vdt == "неопределено":
        type_score = 0.05
        matched_dtype = False
        reason_parts.append("тип_неясен_на_фото")
    else:
        type_score = 0.0
        matched_dtype = False

    comment = _clean(str(photo_finding.get("comment") or "")).lower()
    blob_for_hit = (str(text_damage.get("part") or "") + " " + text_blob).lower()
    extra = 0.0
    hits = 0
    for tok in _part_tokens(str(text_damage.get("part") or "")):
        if len(tok) > 3 and tok in comment:
            hits += 1
    if hits:
        extra = min(0.10, 0.05 * hits)
        reason_parts.append("описание_фото")

    core = min(1.0, side_score + area_score + type_score + extra)
    vconf = float(photo_finding.get("confidence") or 0.0)
    low_vis = vconf < 0.45
    score_base = core * 0.85 if low_vis else core
    if low_vis:
        reason_parts.append("низкая_уверенность_vision")

    fn_label = _effective_photo_filename_for_meta(photo_finding)
    meta = parse_photo_filename_metadata(fn_label)
    fn_bonus, matched_by_fn, fn_reasons = _filename_match_bonuses(text_damage, tz, meta)
    if fn_reasons:
        reason_parts.extend(fn_reasons)

    score = round(min(1.0, score_base + fn_bonus), 4)

    return {
        "score": score,
        "score_base": round(score_base, 4),
        "filename_bonus": fn_bonus,
        "matched_by_filename": matched_by_fn,
        "filename_meta": {
            "detected_part": meta.get("detected_part"),
            "side": meta.get("side"),
            "zone": meta.get("zone"),
            "use_for_matching": meta.get("use_for_matching"),
            "source_label": fn_label,
        },
        "matched_side": matched_side,
        "matched_area": matched_area,
        "matched_damage_type": matched_dtype,
        "reason": ", ".join(reason_parts) if reason_parts else "слабое_совпадение",
    }


def _validation_multiplier(part: str, description: str, damage_validation: dict[str, Any] | None) -> float:
    if not damage_validation or damage_validation.get("error"):
        return 1.0
    pk = _canonical_part_key(part)
    blob = _clean(description).lower()

    mult = 1.0
    for x in damage_validation.get("suspicious_entries") or []:
        if not isinstance(x, dict):
            continue
        if _canonical_part_key(str(x.get("part") or "")) == pk:
            mult *= 0.88
            break
    for x in damage_validation.get("weak_descriptions") or []:
        if not isinstance(x, dict):
            continue
        if _canonical_part_key(str(x.get("part") or "")) == pk:
            wdesc = _clean(str(x.get("description") or "")).lower()
            if not wdesc or wdesc in blob or blob in wdesc:
                mult *= 0.92
                break
    return mult


def _flatten_photo_findings(vision: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(vision, dict) or vision.get("error"):
        return out
    for pd in vision.get("photo_damages") or []:
        if not isinstance(pd, dict):
            continue
        doc_id = pd.get("document_id")
        fn = str(pd.get("filename") or "")
        arch = pd.get("archive_member_name")
        for f in pd.get("findings") or []:
            if not isinstance(f, dict):
                continue
            row = dict(f)
            row["document_id"] = doc_id
            row["filename"] = fn
            if arch:
                row["archive_member_name"] = str(arch)
            out.append(row)
    return out


def _finding_signature(f: dict[str, Any]) -> tuple[Any, ...]:
    return (
        f.get("document_id"),
        str(f.get("archive_member_name") or ""),
        _canonical_part_key(str(f.get("part") or "")),
        str(f.get("damage_type") or ""),
        str(f.get("comment") or "")[:80],
    )


def _vision_globally_insufficient(vision: dict[str, Any], flat: list[dict[str, Any]]) -> bool:
    if not isinstance(vision, dict):
        return True
    if vision.get("error"):
        return True
    # Нет ни одного проанализированного кадра (в т.ч. архив не распакован — см. photo_analysis_blocked_reason).
    if int(vision.get("analyzed_images_count") or 0) <= 0:
        return True
    if not flat:
        return True
    return False


def _status_from_adjusted_score(adj: float) -> str:
    if adj >= _STATUS_VISUAL:
        return "visual_match"
    if adj >= _STATUS_PARTIAL:
        return "partial_match"
    if adj >= _STATUS_NO:
        return "no_match"
    return "insufficient_photo_evidence"


def _get_normalized_text_damages(result_json: dict[str, Any]) -> list[dict[str, Any]]:
    q1g = result_json.get("question_1_gpt") or {}
    if (
        isinstance(q1g, dict)
        and not q1g.get("error")
        and isinstance(q1g.get("normalized_damages"), list)
        and q1g["normalized_damages"]
    ):
        out: list[dict[str, Any]] = []
        for item in q1g["normalized_damages"]:
            if not isinstance(item, dict):
                continue
            out.append(
                {
                    "part": _clean(str(item.get("part") or "")),
                    "damage_type": _clean(str(item.get("damage_type") or "")),
                    "description": _clean(str(item.get("description") or "")),
                    "_source": "gpt",
                }
            )
        return out

    q1a = result_json.get("question_1_analysis") or {}
    nd = q1a.get("normalized_damages") if isinstance(q1a, dict) else None
    if not isinstance(nd, list):
        return []
    out2: list[dict[str, Any]] = []
    for item in nd:
        if not isinstance(item, dict):
            continue
        descs = item.get("descriptions") or []
        if isinstance(descs, list) and descs:
            desc = "; ".join(_clean(str(d)) for d in descs if d)
        else:
            desc = ""
        out2.append(
            {
                "part": _clean(str(item.get("part") or "")),
                "damage_type": _clean(str(item.get("damage_type") or "")),
                "description": desc,
                "_source": "analysis",
            }
        )
    return out2


def _dedupe_matched_docs(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[Any, ...]] = set()
    out: list[dict[str, Any]] = []
    for d in rows:
        if not isinstance(d, dict):
            continue
        key = (d.get("document_id"), str(d.get("filename") or ""))
        if key in seen:
            continue
        seen.add(key)
        out.append(d)
    return out


def _format_matched_docs(best: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not best:
        return []
    fn = str(best.get("filename") or "").strip()
    if best.get("archive_member_name"):
        inner = str(best.get("archive_member_name") or "").strip()
        display = f"{fn} -> {inner}" if fn else inner
    else:
        display = fn
    try:
        did = int(best.get("document_id")) if best.get("document_id") is not None else 0
    except (TypeError, ValueError):
        did = 0
    return [{"document_id": did, "filename": display or fn or "фото"}]


def _photo_evidence_summary(best: dict[str, Any] | None, detail: dict[str, Any] | None) -> str:
    if not best:
        return "Визуальные материалы не содержат однозначно сопоставимого кадра по зоне и типу."
    com = _clean(str(best.get("comment") or ""))
    fn = _clean(str(best.get("filename") or ""))
    tail = f" ({fn})" if fn else ""
    base = com if com else "На фото видна зона, согласуемая с указанной деталью."
    return (base + tail)[:500]


def text_photo_matching_on_error(result_json: dict[str, Any], error: str) -> dict[str, Any]:
    """Безопасный итог при сбое слоя: все текстовые строки — insufficient, без photo-only."""
    rows: list[dict[str, Any]] = []
    for ti in _get_normalized_text_damages(result_json):
        rows.append(
            {
                "part": ti["part"],
                "damage_type_text": ti["damage_type"],
                "description_text": ti["description"],
                "match_status": "insufficient_photo_evidence",
                "match_confidence": 0.0,
                "matched_photo_documents": [],
                "photo_evidence_summary": "Недостаточно данных для сопоставления с фотоматериалами.",
                "requires_human_review": True,
                "matched_by_filename": False,
            }
        )
    sm = {
        "visual_match_count": 0,
        "partial_match_count": 0,
        "no_match_count": 0,
        "insufficient_photo_evidence_count": len(rows),
        "photo_only_findings_count": 0,
    }
    return {
        "text_photo_matching": {
            "rows": rows,
            "photo_only_findings": [],
            "summary": sm,
        },
        "text_photo_matching_debug": {
            "error": error,
            "candidate_pairs_tested": 0,
            "best_matches": [],
            "unmatched_text_damages": [r["part"] for r in rows],
            "unused_photo_findings": [],
            "photo_only_candidates": [],
            "photo_only_exported": [],
        },
        "photo_matches": [],
    }


def build_text_photo_matching(result_json: dict[str, Any]) -> dict[str, Any]:
    """
    Формирует result_json['text_photo_matching'] и debug-блок.
    """
    vision = result_json.get("vision_analysis") or {}
    dv = result_json.get("damage_validation")
    text_items = _get_normalized_text_damages(result_json)
    flat = _flatten_photo_findings(vision)
    global_insuff = _vision_globally_insufficient(vision, flat)

    rows_out: list[dict[str, Any]] = []
    best_matches_log: list[dict[str, Any]] = []
    matched_signatures: set[tuple[Any, ...]] = set()
    candidates_tested = 0

    for ti in text_items:
        part = ti["part"]
        dtype = ti["damage_type"]
        descr = ti["description"]
        desc_text = _clean(f"{dtype} {descr}".strip())

        if global_insuff:
            blocked = str(vision.get("photo_analysis_blocked_reason") or "")
            em = str(vision.get("error_message") or "").strip()
            if blocked == "archive_extraction":
                psum = em or MSG_ARCHIVE_NOT_ANALYZED
            elif blocked == "no_images_in_archives":
                psum = em or MSG_NO_IMAGES_IN_ARCHIVES
            elif blocked == "api_key_missing":
                psum = em or "Визуальный анализ фото недоступен (не настроен API)."
            else:
                psum = (
                    "Недостаточно качественных фотоматериалов для сопоставления "
                    "или визуальный анализ недоступен."
                )
            rows_out.append(
                {
                    "part": part,
                    "damage_type_text": dtype,
                    "description_text": descr,
                    "match_status": "insufficient_photo_evidence",
                    "match_confidence": 0.0,
                    "matched_photo_documents": [],
                    "photo_evidence_summary": psum,
                    "requires_human_review": True,
                    "matched_by_filename": False,
                    "photo_analysis_blocked_reason": blocked or None,
                    "_part_key": _canonical_part_key(part),
                    "_desc_key": _description_merge_key(desc_text),
                }
            )
            continue

        mult = _validation_multiplier(part, desc_text, dv if isinstance(dv, dict) else None)
        scored: list[tuple[float, float, dict[str, Any], dict[str, Any]]] = []
        for f in flat:
            candidates_tested += 1
            dtl = score_text_photo_match(ti, f)
            if "противоречие" in str(dtl.get("reason") or ""):
                continue
            adj = round(min(1.0, dtl["score"] * mult), 4)
            sb = float(dtl.get("score_base") or dtl["score"])
            base_adj = round(min(1.0, sb * mult), 4)
            scored.append((adj, base_adj, f, dtl))
        scored.sort(key=lambda x: -x[0])

        best: dict[str, Any] | None = None
        best_detail: dict[str, Any] | None = None
        best_raw = -1.0
        adj = 0.0
        base_adj = 0.0
        base_raw = 0.0
        if scored:
            adj = scored[0][0]
            base_adj = scored[0][1]
            best = scored[0][2]
            best_detail = scored[0][3]
            best_raw = adj
            base_raw = float((best_detail or {}).get("score_base") or 0)

        status = _status_from_adjusted_score(adj) if scored else "no_match"
        if best_detail and "противоречие" in str(best_detail.get("reason") or ""):
            status = "no_match"
            adj = min(adj, 0.35)

        # Нельзя visual_match только за счёт имени файла (нужно ядро text↔vision).
        if status == "visual_match" and base_adj < 0.50 - 1e-6:
            status = "partial_match"
            adj = min(adj, 0.74)

        md: list[dict[str, Any]] = []
        if scored and status in ("visual_match", "partial_match"):
            matched_bundle = [x for x in scored if x[0] >= _STATUS_PARTIAL - 1e-6]
            if not matched_bundle:
                matched_bundle = [scored[0]]
            merged: list[dict[str, Any]] = []
            for _a, _ba, f, _dtl in matched_bundle:
                merged.extend(_format_matched_docs(f))
            md = _dedupe_matched_docs(merged)
            for _a, _ba, f, _dtl in matched_bundle:
                matched_signatures.add(_finding_signature(f))

        if status == "visual_match" and adj < _STATUS_VISUAL - 0.001:
            status = "partial_match"
        summary = _photo_evidence_summary(best, best_detail)
        matched_by_fn = bool(best_detail and best_detail.get("matched_by_filename"))
        pk_row = _canonical_part_key(part)
        dk_row = _description_merge_key(desc_text)

        rows_out.append(
            {
                "part": part,
                "damage_type_text": dtype,
                "description_text": descr,
                "match_status": status,
                "match_confidence": adj,
                "matched_photo_documents": md,
                "photo_evidence_summary": summary,
                "requires_human_review": status != "visual_match",
                "matched_by_filename": matched_by_fn,
                "_part_key": pk_row,
                "_desc_key": dk_row,
            }
        )
        best_matches_log.append(
            {
                "part": part,
                "best_score_raw": best_raw,
                "score_base_raw": base_raw,
                "adjusted": adj,
                "base_adjusted": base_adj,
                "status": status,
                "matched_by_filename": matched_by_fn,
                "detail": best_detail,
            }
        )

    # photo-only
    unused = [f for f in flat if _finding_signature(f) not in matched_signatures]
    photo_only_candidates: list[dict[str, Any]] = []
    for f in unused:
        photo_only_candidates.append(
            {
                "signature": _finding_signature(f),
                "finding": {
                    "part": f.get("part"),
                    "damage_type": f.get("damage_type"),
                    "confidence": f.get("confidence"),
                    "document_id": f.get("document_id"),
                    "filename": f.get("filename"),
                },
            }
        )

    photo_only_exported: list[dict[str, Any]] = []
    seen_po: set[tuple[Any, ...]] = set()
    for f in unused:
        conf = float(f.get("confidence") or 0.0)
        dt = str(f.get("damage_type") or "").lower().strip()
        part = _clean(str(f.get("part") or ""))
        comment = _clean(str(f.get("comment") or ""))
        if conf < _PHOTO_ONLY_MIN_CONFIDENCE:
            continue
        if dt in ("", "неопределено"):
            continue
        if not part or _is_too_generic_part_local(part):
            continue
        if len(comment) < _COMMENT_MIN_FOR_PHOTO_ONLY:
            continue
        sig = _finding_signature(f)
        if sig in seen_po:
            continue
        seen_po.add(sig)
        vs = str(f.get("vehicle_side") or "неопределено").strip().lower()
        if vs not in ("левая", "правая", "передняя", "задняя", "неопределено"):
            vs = "неопределено"
        sev = str(f.get("severity") or "undetermined").strip().lower()
        if sev not in ("minor", "moderate", "severe", "undetermined"):
            sev = "undetermined"
        photo_only_exported.append(
            {
                "part": part,
                "vehicle_side": vs,
                "damage_type": dt,
                "severity": sev,
                "confidence": round(conf, 3),
                "matched_photo_documents": _format_matched_docs(f),
                "comment": comment[:400],
                "report_label": "предположительно по фото",
                "requires_human_review": True,
            }
        )

    sm = {
        "visual_match_count": sum(1 for r in rows_out if r["match_status"] == "visual_match"),
        "partial_match_count": sum(1 for r in rows_out if r["match_status"] == "partial_match"),
        "no_match_count": sum(1 for r in rows_out if r["match_status"] == "no_match"),
        "insufficient_photo_evidence_count": sum(
            1 for r in rows_out if r["match_status"] == "insufficient_photo_evidence"
        ),
        "photo_only_findings_count": len(photo_only_exported),
    }

    unmatched_text = [r["part"] for r in rows_out if r["match_status"] != "visual_match"]

    debug = {
        "candidate_pairs_tested": candidates_tested,
        "best_matches": best_matches_log,
        "unmatched_text_damages": unmatched_text,
        "unused_photo_findings": [x["finding"] for x in photo_only_candidates],
        "photo_only_candidates": photo_only_candidates,
        "photo_only_exported": [dict(x) for x in photo_only_exported],
    }

    photo_matches_out: list[dict[str, Any]] = []
    for r in rows_out:
        if not isinstance(r, dict):
            continue
        names: list[str] = []
        for d in r.get("matched_photo_documents") or []:
            if isinstance(d, dict):
                fn = str(d.get("filename") or "").strip()
                if fn:
                    names.append(fn)
        photo_matches_out.append(
            {
                "damage_id": f'{r.get("_part_key")}|{r.get("_desc_key")}',
                "matched_images": names,
                "confidence": float(r.get("match_confidence") or 0.0),
            }
        )

    return {
        "text_photo_matching": {
            "rows": rows_out,
            "photo_only_findings": photo_only_exported,
            "summary": sm,
        },
        "text_photo_matching_debug": debug,
        "photo_matches": photo_matches_out,
    }


def _combined_desc_from_tpm_row(row: dict[str, Any]) -> str:
    return _clean(
        f'{row.get("damage_type_text") or ""} {row.get("description_text") or ""}'.strip()
    )


def lookup_text_photo_row(
    part_name: str,
    damage_description: str,
    tpm: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Сопоставление строки экспорта с result_json['text_photo_matching']['rows']."""
    if not tpm or not isinstance(tpm, dict):
        return None
    rows = tpm.get("rows") or []
    if not rows:
        return None
    pk = _canonical_part_key(part_name)
    dk = _description_merge_key(str(damage_description or ""))
    for r in rows:
        if not isinstance(r, dict):
            continue
        if _canonical_part_key(str(r.get("part") or "")) != pk:
            continue
        if _description_merge_key(_combined_desc_from_tpm_row(r)) == dk:
            return r
    for r in rows:
        if not isinstance(r, dict):
            continue
        if _canonical_part_key(str(r.get("part") or "")) == pk:
            return r
    return None


def client_phrase_for_match_row(public_row: dict[str, Any]) -> str:
    """
    Колонка «Примечание»: только перечень файлов фото, без оценочных формулировок.
    Обязательны реальные имена из vision; без имён визуальное совпадение не фиксируем.
    """
    st = str(public_row.get("match_status") or "")
    docs = public_row.get("matched_photo_documents") or []
    names: list[str] = []
    for d in docs:
        if isinstance(d, dict):
            fn = str(d.get("filename") or "").strip()
            if fn:
                names.append(fn)
    if st in ("visual_match", "partial_match"):
        if not names:
            return ""
        return "Фото: " + ", ".join(names)
    if st == "no_match":
        return "Фото отсутствуют"
    return ""


# --- Формулировки для DOCX: блок «только по фото» (без галлюцинаций; только правила + данные finding) ---

_UKAZANO_RE = re.compile(
    r"(?iu)\bуказан(?:о|а|ы|ное|ный|ная|ные)\b\s*,?\s*(?:что\s+)?"
)

_EXPAND_SHORT_DAMAGE_TYPE: dict[str, str] = {
    "деформация": "деформация с нарушением формы детали",
    "царапина": "царапины и потёртости лакокрасочного покрытия",
    "скол": "сколы лакокрасочного покрытия",
    "вмятина": "вмятина с изменением геометрии поверхности",
    "трещина": "трещина в материале детали",
    "разрыв": "разрыв или нарушение целости элемента",
    "потертость": "потёртости и износ лакокрасочного покрытия",
}

_VISION_SIDES = frozenset({"левая", "правая", "передняя", "задняя", "неопределено"})

_SIDE_HINT_IN_PART: dict[str, tuple[str, ...]] = {
    "левая": ("лев", "левая", "левое", "левый"),
    "правая": ("прав", "правая", "правое", "правый"),
    "передняя": ("передн", "передняя", "передний", "капот", "бампер перед"),
    "задняя": ("задн", "задняя", "задний"),
}


def _side_already_in_part(part: str, vehicle_side: str) -> bool:
    if vehicle_side == "неопределено":
        return True
    pl = part.lower()
    for hint in _SIDE_HINT_IN_PART.get(vehicle_side, ()):
        if hint in pl:
            return True
    return False


def _part_label_for_photo_only(part: str, vehicle_side: str) -> str:
    p = _clean(part)
    if not p:
        return "Деталь"
    vs = (vehicle_side or "неопределено").strip().lower()
    if vs not in _VISION_SIDES:
        vs = "неопределено"
    if vs != "неопределено" and not _side_already_in_part(p, vs):
        side_human = {
            "левая": "левая сторона",
            "правая": "правая сторона",
            "передняя": "передняя зона",
            "задняя": "задняя зона",
        }.get(vs, "")
        if side_human:
            return f"{p[0].upper()}{p[1:]} ({side_human})"
    return f"{p[0].upper()}{p[1:]}"


def _strip_ukazano_and_normalize_comment(comment: str) -> str:
    t = _clean((comment or "").replace("\xa0", " "))
    t = _UKAZANO_RE.sub("", t)
    t = re.sub(r"(?iu)\bуказано\b", "", t)
    t = re.sub(r"(?iu)\bуказана\b", "", t)
    t = re.sub(r"(?iu)\bуказаны\b", "", t)
    return _clean(t)


def _generic_damage_word(s: str) -> bool:
    low = s.strip().lower().strip(".,;:")
    return low in ("повреждение", "повреждения", "дефект", "дефекты", "повреждено")


def _merge_type_comment_expanded(damage_type: str, comment_clean: str) -> str:
    dt = (damage_type or "").strip().lower()
    com = comment_clean.strip()
    expanded = _EXPAND_SHORT_DAMAGE_TYPE.get(dt, "")

    if dt == "неопределено":
        if com:
            return com[0].lower() + com[1:] if len(com) > 1 else com
        return "изменение состояния детали по внешнему виду"

    if _generic_damage_word(dt) or (not expanded and dt in ("повреждение", "повреждения")):
        if com and not _generic_damage_word(com) and len(com) > 3:
            return com[0].lower() + com[1:] if len(com) > 1 else com
        if com and _generic_damage_word(com) and len(com) <= 12:
            return "изменение состояния детали по внешнему виду"
        if com:
            return com[0].lower() + com[1:] if len(com) > 1 else com
        return "изменение состояния детали по внешнему виду"

    if not expanded:
        expanded = damage_type.strip() if damage_type and dt != "неопределено" else ""

    if not com:
        out = expanded or "изменение по внешнему виду"
    else:
        c_low = com.lower()
        e_low = expanded.lower() if expanded else ""
        if expanded and (c_low == dt or c_low == e_low):
            out = expanded
        elif expanded and (e_low in c_low or (len(com) > len(expanded) + 8 and dt in c_low)):
            out = com[0].lower() + com[1:] if len(com) > 1 else com
        elif expanded and expanded.lower() not in c_low:
            out = f"{expanded}; {com[0].lower()}{com[1:]}"
        else:
            out = com[0].lower() + com[1:] if len(com) > 1 else com

    low_out = out.lower()
    for short, long_phrase in _EXPAND_SHORT_DAMAGE_TYPE.items():
        if low_out == short:
            out = long_phrase
            break
    return out


def enhance_photo_only_description(finding: dict[str, Any]) -> str:
    """
    Краткая номинальная формулировка для блока «дополнительно по фото» (как в акте):
    тип + деталь + уточнение; только данные finding, без оценочных вводных.
    """
    from app.services.reporting.docx_expert_style import strip_expert_banned_phrases

    if not isinstance(finding, dict):
        return "Элемент кузова: изменение по внешнему виду"

    part_raw = str(finding.get("part") or "").strip()
    dt_raw = str(finding.get("damage_type") or "").strip().lower()
    vs_raw = str(finding.get("vehicle_side") or "неопределено").strip().lower()
    if vs_raw not in _VISION_SIDES:
        vs_raw = "неопределено"
    comment_raw = str(finding.get("comment") or "").strip()

    part_label = _part_label_for_photo_only(part_raw, vs_raw)
    comment_clean = _strip_ukazano_and_normalize_comment(comment_raw)
    middle = _merge_type_comment_expanded(dt_raw, comment_clean)
    middle = strip_expert_banned_phrases(middle.strip())
    if not middle:
        middle = "изменение по внешнему виду"
    if middle and middle[0].islower():
        middle = middle[0].upper() + middle[1:]
    body = f"{part_label}: {middle}"
    body = strip_expert_banned_phrases(body)
    body = re.sub(r"\s+", " ", body).strip()
    return body
