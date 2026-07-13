from __future__ import annotations

from typing import Any


def route_documents_for_analysis(text_results: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """
    Раскладывает документы по группам на основании их doc_type.

    Вход ожидается как список словарей вида:
    {
      "document_id": 1,
      "filename": "...",
      "doc_type": "expert_report" | ...
    }

    Возвращает структуру:
    {
      "damage_sources": [...],
      "circumstance_sources": [...],
      "calculation_sources": [...],
      "photo_sources": [...],
      "other_sources": [...]
    }
    """
    damage_types = {"expert_report", "inspection_report", "calculation"}
    circumstance_types = {"claim_statement", "police_document", "accident_scheme"}
    calculation_types = {"calculation"}
    photo_types = {"photo"}
    # ZIP/RAR с фотографиями — в vision (извлекаются jpg/jpeg/png), иначе остаются в other.
    archive_for_vision_types = {"archive_photos", "archive_other"}

    groups: dict[str, list[dict[str, Any]]] = {
        "damage_sources": [],
        "circumstance_sources": [],
        "calculation_sources": [],
        "photo_sources": [],
        "other_sources": [],
    }

    for item in text_results:
        doc_type = (item.get("doc_type") or "").lower()
        if doc_type in damage_types:
            groups["damage_sources"].append(item)
            if doc_type in calculation_types:
                groups["calculation_sources"].append(item)
        elif doc_type in circumstance_types:
            groups["circumstance_sources"].append(item)
        elif doc_type in photo_types:
            groups["photo_sources"].append(item)
        elif doc_type in archive_for_vision_types:
            fn = str(item.get("filename") or "").lower()
            ext = fn.rsplit(".", 1)[-1] if "." in fn else ""
            if ext in ("zip", "rar"):
                groups["photo_sources"].append(item)
            else:
                groups["other_sources"].append(item)
        else:
            groups["other_sources"].append(item)

    return groups

