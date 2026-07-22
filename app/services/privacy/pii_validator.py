"""Проверка обезличенного payload перед отправкой во внешний ИИ."""

from __future__ import annotations

import json
import re
from typing import Any

from app.core.logger import get_logger
from app.services.privacy.pii_anonymizer import PLACEHOLDER_RE

logger = get_logger(__name__)


class PiiLeakError(RuntimeError):
    """В тексте для ИИ остались признаки персональных данных."""

    def __init__(self, message: str, *, case_id: int, leak_kinds: list[str]) -> None:
        super().__init__(message)
        self.case_id = case_id
        self.leak_kinds = leak_kinds


# Паттерны «остаточного» PII (после обезличивания). Не логируем совпадения.
_LEAK_CHECKS: list[tuple[str, re.Pattern[str]]] = [
    ("email", re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")),
    (
        "phone",
        re.compile(
            r"(?<!\d)(?:\+7|8)[\s\-]?(?:\(?\d{3}\)?[\s\-]?)?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}(?!\d)"
        ),
    ),
    (
        "vin",
        re.compile(r"\b(?=[A-HJ-NPR-Z0-9]*[A-Za-z])(?=[A-HJ-NPR-Z0-9]*\d)[A-HJ-NPR-Z0-9]{17}\b", re.I),
    ),
    (
        "plate",
        re.compile(
            r"(?i)(?<![A-ZА-ЯЁ0-9])"
            r"[АВЕКМНОРСТУХABEKMHOPCTYX]\d{3}[АВЕКМНОРСТУХABEKMHOPCTYX]{2}\d{2,3}"
            r"(?![A-ZА-ЯЁ0-9])"
        ),
    ),
    (
        "passport",
        re.compile(r"\b\d{2}\s\d{2}\s\d{6}\b"),
    ),
    (
        "bank_account",
        re.compile(r"\b\d{20}\b"),
    ),
    (
        "snils",
        re.compile(r"\b\d{3}-\d{3}-\d{3}\s?\d{2}\b"),
    ),
    (
        "fio_like",
        re.compile(
            r"(?<![А-ЯЁа-яё\*])([А-ЯЁ][а-яё]{2,30}\s+[А-ЯЁ][а-яё]{2,30}\s+[А-ЯЁ][а-яё]{2,30})(?![А-ЯЁа-яё\*])"
        ),
    ),
]

_TECH_BLOCKLIST_FOR_FIO = frozenset(
    {
        "передний",
        "передняя",
        "задний",
        "задняя",
        "левый",
        "левая",
        "правый",
        "правая",
        "бампер",
        "крыло",
        "капот",
    }
)


def _strip_placeholders(text: str) -> str:
    return PLACEHOLDER_RE.sub(" ", text)


def _payload_to_text(payload: Any) -> str:
    if isinstance(payload, str):
        return payload
    try:
        return json.dumps(payload, ensure_ascii=False)
    except TypeError:
        return str(payload)


def validate_before_ai_request(case_id: int, payload: Any) -> None:
    """
    Если найдены остаточные PII — бросает PiiLeakError.
    В лог пишутся только case_id и виды утечек (без значений).
    """
    raw = _payload_to_text(payload)
    scanned = _strip_placeholders(raw)
    leaks: list[str] = []

    for kind, pattern in _LEAK_CHECKS:
        for m in pattern.finditer(scanned):
            if kind == "fio_like":
                words = m.group(1).lower().split()
                if any(w in _TECH_BLOCKLIST_FOR_FIO for w in words):
                    continue
            leaks.append(kind)
            break

    # Адресные маркеры с последующим текстом без placeholder
    if re.search(
        r"(?i)(?:адрес\s+страхователя|проживающ\w*\s+по\s+адресу)\s*:\s*[^*\n]{8,}",
        scanned,
    ):
        leaks.append("address")

    if re.search(r"(?i)полис\s*№\s*[A-ZА-ЯЁ0-9\-]{6,}", scanned):
        leaks.append("policy")

    if leaks:
        unique = sorted(set(leaks))
        logger.error(
            "[case_id=%s] PII validation FAILED kinds=%s — внешний запрос заблокирован",
            case_id,
            ",".join(unique),
        )
        raise PiiLeakError(
            "Обнаружены необезличенные персональные данные — запрос во внешний ИИ заблокирован",
            case_id=case_id,
            leak_kinds=unique,
        )

    logger.info("[case_id=%s] PII validation OK", case_id)
