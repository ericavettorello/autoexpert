"""
Блок 3 DOCX: полный перечень снимков из vision_analysis с привязкой к детали/повреждению.
Только данные из результатов анализа (без выдумывания имён файлов и деталей).
"""

from __future__ import annotations

import re
from typing import Any

from app.services.reporting.docx_expert_style import strip_expert_banned_phrases

_GENERIC_PARTS = frozenset(
    {
        "кузов",
        "автомобиль",
        "машина",
        "авто",
        "тс",
        "часть",
        "деталь",
        "транспортное средство",
        "элемент кузова",
    }
)


def photo_entry_display_label(entry: dict[str, Any]) -> str:
    """Короткая метка снимка: файл или архив -> член (как в сопоставлении)."""
    fn = str(entry.get("filename") or "").strip()
    am = str(entry.get("archive_member_name") or "").strip()
    if am:
        am = am.replace("\\", "/").strip("/")
        return f"{fn} -> {am}" if fn else am
    return fn or "—"


def _part_too_generic(part: str) -> bool:
    pl = part.strip().lower().rstrip(".")
    if len(pl) < 2:
        return True
    if pl in _GENERIC_PARTS:
        return True
    return False


def _pick_primary_finding(findings: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Основной дефект на снимке: максимальная уверенность среди находок с confidence >= 0.5."""
    if not findings:
        return None
    ok = [f for f in findings if float(f.get("confidence") or 0) >= 0.5]
    pool = ok if ok else findings
    return max(pool, key=lambda f: float(f.get("confidence") or 0))


def _damage_phrase_from_finding(f: dict[str, Any]) -> str:
    dt = str(f.get("damage_type") or "").strip()
    com = str(f.get("comment") or "").strip()
    com = strip_expert_banned_phrases(com)
    if len(com) > 180:
        com = com[:177].rstrip() + "…"
    parts = [x for x in (dt, com) if x]
    return ", ".join(parts) if parts else "повреждение"


def format_block3_line_for_photo_entry(
    label: str,
    finding: dict[str, Any] | None,
) -> str:
    """
    Одна строка блока 3: IMG — деталь (характер) или неопределённость.
    При низкой уверенности / общей детали — строго без додумывания.
    """
    label = label.strip() or "—"
    if finding is None:
        return f"{label} — не удалось однозначно определить деталь"

    conf = float(finding.get("confidence") or 0)
    if conf < 0.5:
        return f"{label} — не удалось однозначно определить деталь"

    if finding.get("requires_human_review") and conf < 0.65:
        return f"{label} — не удалось однозначно определить деталь"

    part = str(finding.get("part") or "").strip()
    if not part or _part_too_generic(part):
        return f"{label} — не удалось однозначно определить деталь"

    dmg = _damage_phrase_from_finding(finding)
    dmg = re.sub(r"\s+", " ", dmg).strip()
    if not dmg:
        return f"{label} — не удалось однозначно определить деталь"

    return f"{label} — {part} ({dmg})"


def build_block3_catalog_lines(result_json: dict[str, Any]) -> list[str]:
    """
    Строки для блока 3: по одному снимку из vision_analysis.photo_damages, порядок — как в массиве.
    """
    va = result_json.get("vision_analysis") or {}
    if not isinstance(va, dict):
        return []
    pd = va.get("photo_damages") or []
    if not isinstance(pd, list):
        return []

    lines: list[str] = []
    for entry in pd:
        if not isinstance(entry, dict):
            continue
        label = photo_entry_display_label(entry)
        if not label or label == "—":
            continue
        findings_raw = entry.get("findings") or []
        findings = [f for f in findings_raw if isinstance(f, dict)]
        primary = _pick_primary_finding(findings) if findings else None
        lines.append(format_block3_line_for_photo_entry(label, primary))

    return lines


def build_skipped_photo_lines(result_json: dict[str, Any]) -> list[str]:
    """Краткий перечень файлов, по которым анализ не дал результата (из vision skipped)."""
    va = result_json.get("vision_analysis") or {}
    if not isinstance(va, dict):
        return []
    skipped = va.get("skipped_files") or []
    if not isinstance(skipped, list):
        return []
    out: list[str] = []
    for s in skipped:
        if not isinstance(s, dict):
            continue
        fn = str(s.get("filename") or "").strip()
        if not fn:
            continue
        am = str(s.get("archive_member_name") or "").strip()
        reason = str(s.get("reason") or "").strip()
        label = f"{fn} -> {am}" if am else fn
        if reason:
            out.append(f"{label} — не обработано ({reason})")
        else:
            out.append(f"{label} — не обработано")
    return out
