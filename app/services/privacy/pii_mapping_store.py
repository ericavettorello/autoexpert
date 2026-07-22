"""Хранилище соответствий placeholder ↔ зашифрованное исходное значение (по case_id)."""

from __future__ import annotations

import re
import threading
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logger import get_logger
from app.models.pii_mapping import CasePiiMapping
from app.services.privacy.pii_crypto import decrypt_value, encrypt_value, value_hash

logger = get_logger(__name__)

_PLACEHOLDER_IDX_RE = re.compile(r"\*\*\*[A-ZА-ЯЁ0-9]+_(\d+)(?:_[A-ZА-ЯЁ]+)?\*\*\*", re.I)


def format_placeholder(
    entity_type: str, index: int, *, case_suffix: str | None = None
) -> str:
    if case_suffix:
        return f"***{entity_type}_{index}_{case_suffix}***"
    return f"***{entity_type}_{index}***"


def _index_from_placeholder(placeholder: str) -> int | None:
    m = _PLACEHOLDER_IDX_RE.fullmatch(placeholder.strip())
    if not m:
        return None
    return int(m.group(1))


class PiiMappingStore(Protocol):
    def get_or_create_placeholder(
        self,
        case_id: int,
        entity_type: str,
        original_value: str,
        *,
        case_suffix: str | None = None,
        base_value_hash: str | None = None,
    ) -> str: ...

    def get_restore_map(self, case_id: int) -> dict[str, str]: ...

    def count_entities(self, case_id: int) -> int: ...


class InMemoryPiiMappingStore:
    """Для тестов без PostgreSQL."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # case_id -> rows: placeholder, entity_type, original, value_hash, family_hash
        self._rows: dict[int, list[tuple[str, str, str, str, str]]] = {}
        self._type_counters: dict[tuple[int, str], int] = {}
        self._family_index: dict[tuple[int, str, str], int] = {}

    def _next_type_index(self, case_id: int, entity_type: str) -> int:
        key = (case_id, entity_type)
        self._type_counters[key] = self._type_counters.get(key, 0) + 1
        return self._type_counters[key]

    def get_or_create_placeholder(
        self,
        case_id: int,
        entity_type: str,
        original_value: str,
        *,
        case_suffix: str | None = None,
        base_value_hash: str | None = None,
    ) -> str:
        original_value = (original_value or "").strip()
        if not original_value:
            return original_value
        vh = value_hash(original_value, entity_type=entity_type)
        family = base_value_hash or vh
        with self._lock:
            rows = self._rows.setdefault(case_id, [])
            for ph, et, _orig, h, _fam in rows:
                if et == entity_type and h == vh:
                    return ph
            fam_key = (case_id, entity_type, family)
            if fam_key not in self._family_index:
                self._family_index[fam_key] = self._next_type_index(case_id, entity_type)
            idx = self._family_index[fam_key]
            ph = format_placeholder(entity_type, idx, case_suffix=case_suffix)
            rows.append((ph, entity_type, original_value, vh, family))
            return ph

    def get_restore_map(self, case_id: int) -> dict[str, str]:
        with self._lock:
            return {ph: orig for ph, _et, orig, _h, _f in self._rows.get(case_id, [])}

    def count_entities(self, case_id: int) -> int:
        with self._lock:
            return len(self._rows.get(case_id, []))


class DbPiiMappingStore:
    def __init__(self, db: Session) -> None:
        self._db = db
        # family_hash -> assigned index (session-local cache)
        self._family_index: dict[tuple[int, str, str], int] = {}

    def _max_index(self, case_id: int, entity_type: str) -> int:
        rows = self._db.scalars(
            select(CasePiiMapping).where(
                CasePiiMapping.case_id == case_id,
                CasePiiMapping.entity_type == entity_type,
            )
        ).all()
        max_idx = 0
        for r in rows:
            idx = _index_from_placeholder(r.placeholder)
            if idx is not None:
                max_idx = max(max_idx, idx)
        return max_idx

    def get_or_create_placeholder(
        self,
        case_id: int,
        entity_type: str,
        original_value: str,
        *,
        case_suffix: str | None = None,
        base_value_hash: str | None = None,
    ) -> str:
        original_value = (original_value or "").strip()
        if not original_value:
            return original_value
        vh = value_hash(original_value, entity_type=entity_type)
        family = base_value_hash or vh

        existing = self._db.scalar(
            select(CasePiiMapping).where(
                CasePiiMapping.case_id == case_id,
                CasePiiMapping.entity_type == entity_type,
                CasePiiMapping.value_hash == vh,
            )
        )
        if existing:
            return existing.placeholder

        fam_key = (case_id, entity_type, family)
        if fam_key not in self._family_index:
            # Try reuse index from any mapping that shares family via nominative hash == family
            if base_value_hash:
                base_row = self._db.scalar(
                    select(CasePiiMapping).where(
                        CasePiiMapping.case_id == case_id,
                        CasePiiMapping.entity_type == entity_type,
                        CasePiiMapping.value_hash == base_value_hash,
                    )
                )
                if base_row:
                    idx0 = _index_from_placeholder(base_row.placeholder)
                    if idx0 is not None:
                        self._family_index[fam_key] = idx0
            if fam_key not in self._family_index:
                self._family_index[fam_key] = self._max_index(case_id, entity_type) + 1

        idx = self._family_index[fam_key]
        ph = format_placeholder(entity_type, idx, case_suffix=case_suffix)
        row = CasePiiMapping(
            case_id=case_id,
            placeholder=ph,
            entity_type=entity_type,
            encrypted_original_value=encrypt_value(original_value),
            value_hash=vh,
        )
        self._db.add(row)
        try:
            self._db.commit()
        except Exception:
            self._db.rollback()
            again = self._db.scalar(
                select(CasePiiMapping).where(
                    CasePiiMapping.case_id == case_id,
                    CasePiiMapping.entity_type == entity_type,
                    CasePiiMapping.value_hash == vh,
                )
            )
            if again:
                return again.placeholder
            raise
        logger.info(
            "[case_id=%s] PII mapping created entity_type=%s index=%s",
            case_id,
            entity_type,
            idx,
        )
        return ph

    def get_restore_map(self, case_id: int) -> dict[str, str]:
        rows = self._db.scalars(
            select(CasePiiMapping).where(CasePiiMapping.case_id == case_id)
        ).all()
        return {r.placeholder: decrypt_value(r.encrypted_original_value) for r in rows}

    def count_entities(self, case_id: int) -> int:
        return len(
            list(
                self._db.scalars(
                    select(CasePiiMapping.id).where(CasePiiMapping.case_id == case_id)
                ).all()
            )
        )


_default_memory = InMemoryPiiMappingStore()


def get_memory_store() -> InMemoryPiiMappingStore:
    return _default_memory


def reset_memory_store() -> InMemoryPiiMappingStore:
    global _default_memory
    _default_memory = InMemoryPiiMappingStore()
    return _default_memory
