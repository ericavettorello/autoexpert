from __future__ import annotations

import re
from typing import Optional


PHOTO_EXTS = {"jpg", "jpeg", "png", "webp"}
# Не обрабатываются как изображения: не OCR, не Vision (до шага распаковки)
ARCHIVE_EXTS = {"zip", "rar", "7z"}

# Для rule-based классификации используем простые подстроки.
_FILENAME_KEYWORDS: dict[str, list[str]] = {
    "expert_report": [
        "эксперт",
        "экспертное заключение",
        "заключение",
        "ответ на вопрос",
        "таблица",
        "zakluchen",
        "expert",
    ],
    "inspection_report": [
        "акт осмотра",
        "осмотр транспортного средства",
        "осмотр транспорт",
        "осмотр тс",
        "осмотр",
        "akt",
        "inspection",
    ],
    "calculation": [
        "калькуляц",
        "расчет",
        "расчёт",
        "стоимость ремонта",
        "нормо-час",
        "запчаст",
        "calculation",
        "smet",
    ],
    "claim_statement": [
        "заявление",
        "заявление о страховом случае",
        "страхов",
        "обстоятельства дтп",
        "заявитель",
        "claim",
        "application",
    ],
    "police_document": [
        "постановлен",
        "определен",
        "протокол",
        "справка о дтп",
        "справка",
        "объяснен",
        "police",
        "agency",
    ],
    "accident_scheme": [
        "схема дтп",
        "место столкновения",
        "траектория",
        "схема",
        "scheme",
        "diagram",
    ],
    "other": [],
}

_TEXT_KEYWORDS: dict[str, list[str]] = {
    "expert_report": [
        "экспертное заключение",
        "экспертное исследование",
        "ответ на вопрос",
        "таблица",
        "эксперт",
    ],
    "inspection_report": [
        "акт осмотра",
        "осмотр транспортного средства",
        "описание выявленных повреждений",
        "описание повреждений",
        "перечень повреждений",
        "повреждения",
        "дефекты",
        "фотоматериалы",
        "фотоматериал",
        "приложение",
        "осмотр тс",
        "осмотр",
    ],
    "calculation": [
        "калькуляция",
        "стоимость ремонта",
        "нормо-час",
        "стоимость запасных частей",
        "расчет",
        "расчёт",
    ],
    "claim_statement": [
        "заявление о страховом случае",
        "обстоятельства дтп",
        "заявитель",
        "прошу",
        "страхов",
    ],
    "police_document": [
        "постановлен",
        "определен",
        "протокол",
        "справка о дтп",
        "объяснение",
        "компетент",
        "орган",
    ],
    "accident_scheme": [
        "схема дтп",
        "место столкновения",
        "траектория",
        "схема",
    ],
    "other": [],
}


def _normalize_for_search(value: str) -> str:
    # Унифицируем ё и пробельные символы.
    v = value.lower().replace("ё", "е")
    v = re.sub(r"\s+", " ", v).strip()
    return v


def _infer_by_keywords(source: str, keywords_by_type: dict[str, list[str]]) -> tuple[Optional[str], int]:
    source_n = _normalize_for_search(source)
    if not source_n:
        return None, 0

    # Считаем количество совпадений для каждого типа.
    scores: dict[str, int] = {}
    for doc_type, keywords in keywords_by_type.items():
        if doc_type == "other":
            continue
        score = 0
        for kw in keywords:
            if kw and kw in source_n:
                score += 1
        scores[doc_type] = score

    best_type = max(scores.items(), key=lambda x: x[1])[0]
    best_score = scores.get(best_type, 0)
    return (best_type, best_score) if best_score > 0 else (None, 0)


def upgrade_other_with_inspection_damage_signals(
    doc_type: str,
    confidence: float,
    text: str | None,
) -> tuple[str, float]:
    """
    Если документ ушёл в other, но в тексте явно осмотр + повреждения/дефекты —
    классифицируем как inspection_report (не терять источник damage_sources).
    """
    if doc_type != "other" or not text or len(text.strip()) < 60:
        return doc_type, confidence
    t = _normalize_for_search(text)
    inspection_markers = (
        "акт осмотра",
        "осмотр тс",
        "осмотр транспортного средства",
        "осмотр транспортного",
        "осмотр транспорт",
    )
    damage_markers = (
        "поврежден",
        "повреждения",
        "дефект",
        "дефекты",
        "описание повреждений",
        "перечень повреждений",
        "характер повреждений",
        "вмятин",
        "царапин",
        "деформац",
    )
    has_insp = any(m in t for m in inspection_markers)
    has_dmg = any(m in t for m in damage_markers)
    if has_insp and has_dmg:
        return "inspection_report", max(confidence, 0.72)
    return doc_type, confidence


def detect_document_type_with_confidence(
    filename: str | None,
    file_type: str | None,
    text: str | None,
) -> tuple[str, float]:
    """
    Rule-based определение типа документа с confidence.

    Confidence (0..1):
    - по расширению фото: высокий
    - по filename: средне-высокий
    - по text: средний
    - fallback other: низкий
    """
    filename_n = _normalize_for_search(filename or "")
    file_type_n = _normalize_for_search(file_type or "")
    text_n = _normalize_for_search(text or "")

    # 1) Фото по расширению/имени файла
    ext = file_type_n.strip().replace(".", "")
    if not ext and "." in filename_n:
        ext = filename_n.rsplit(".", 1)[-1]

    if ext in PHOTO_EXTS:
        return "photo", 0.95
    if ext in ARCHIVE_EXTS or any(filename_n.endswith(f".{a}") for a in ARCHIVE_EXTS):
        # Архив не фото: не отправлять в vision/OCR как картинку
        if any(
            x in filename_n
            for x in (
                "фото",
                "фототаб",
                "fototab",
                "foto",
                "photo",
                "pic",
                "image",
                "сним",
            )
        ):
            return "archive_photos", 0.62
        return "archive_other", 0.55

    if any(filename_n.endswith(f".{photo_ext}") for photo_ext in PHOTO_EXTS):
        return "photo", 0.9

    # 2) По filename
    inferred, score = _infer_by_keywords(filename_n, _FILENAME_KEYWORDS)
    if inferred:
        confidence = min(0.9, 0.6 + 0.1 * max(score - 1, 0))
        return inferred, confidence

    # 3) По text
    inferred, score = _infer_by_keywords(text_n, _TEXT_KEYWORDS)
    if inferred:
        confidence = min(0.85, 0.5 + 0.08 * max(score - 1, 0))
        return inferred, confidence

    other_conf = 0.3
    upgraded, up_conf = upgrade_other_with_inspection_damage_signals("other", other_conf, text)
    if upgraded != "other":
        return upgraded, up_conf

    return "other", other_conf


def detect_document_type(
    filename: str | None,
    file_type: str | None,
    text: str | None,
) -> str:
    """
    Rule-based определение типа документа.

    Приоритет:
    1) расширение (photo | archive_*)
    2) filename
    3) text
    4) other
    """
    doc_type, _confidence = detect_document_type_with_confidence(filename, file_type, text)
    return doc_type

