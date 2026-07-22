"""
Vision-слой: визуально наблюдаемые повреждения по фотографиям через ProxyAPI Vision.

Важно:
- это дополнительный источник данных;
- модуль не отвечает на Question 1/2 и не делает юридических выводов;
- модуль возвращает только структурированный JSON для result_json["vision_analysis"].
"""

from __future__ import annotations

import base64
import io
import json
import re
import shutil
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageStat

from app.core.config import settings
from app.core.logger import get_logger
from app.models.document import Document
from app.services.files.archive_photo_extractor import extract_images_from_archive
from app.services.parsing.detect_document_type import ARCHIVE_EXTS, PHOTO_EXTS
from app.services.llm.proxyapi_client import ProxyAPIError
from app.services.privacy.pii_anonymizer import anonymize_filename
from app.services.privacy.pii_image_redactor import cleanup_redacted_temp, redact_image_for_vision
from app.services.privacy.pii_mapping_store import DbPiiMappingStore, get_memory_store
from app.services.privacy.secure_ai_gateway import (
    PiiLeakError,
    PrivacyConfigError,
    send_anonymized_multimodal,
)
from app.db.session import SessionLocal

logger = get_logger(__name__)

# Сообщения для result_json / UI (не путать с «плохим качеством фото»).
MSG_ZIP_RECOMMENDED = (
    "Рекомендуемый формат архива с фотографиями — ZIP. RAR может поддерживаться ограниченно."
)
MSG_ARCHIVE_NOT_ANALYZED = (
    "Фотографии не были проанализированы, так как архив не удалось распаковать."
)
MSG_RAR_FALLBACK = (
    "Загрузите архив в формате ZIP либо отдельные файлы JPEG или PNG."
)
MSG_NO_IMAGES_IN_ARCHIVES = (
    "В загруженных архивах не найдено изображений в форматах JPG, JPEG или PNG."
)

SYSTEM_PROMPT_VISION = """Ты — модуль визуального анализа повреждений автомобиля по фото.

Узел фары: корпус фары, кромка, панель в зоне крепления, пластик рядом с фарой — это ОДНА деталь.
В поле part указывай «правая фара» / «левая фара» / «передняя фара» / «задняя фара» (по ракурсу и стороне), не дроби на отдельные «корпус фары» и «панель у фары» для одной и той же фары.

ЖЁСТКИЕ правила (нарушение недопустимо):
- Анализируй ТОЛЬКО то, что явно и однозначно видно на изображении.
- Если НЕТ явного визуального повреждения — верни ровно "findings": [] (пустой массив).
- Запрещено предполагать, додумывать, использовать формулировки «возможно», «вероятно», «предположительно».
- Если есть сомнение, неясность, плохой ракурс или не видно детали ТС — НЕ добавляй элемент в findings;
  в таком случае можно указать requires_human_review: true только БЕЗ записей в findings (массив пустой).
- Не добавляй finding, если нужен человек для проверки: при сомнении — findings: [].
- Не делай юридических выводов и не определяй вину.
- Не отвечай на Question 1/Question 2.
- Не утверждай, что повреждение получено именно в данном ДТП.
- При размытом/очень тёмном кадре, когда объект не различим — findings: [].
- Верни СТРОГО JSON-объект, без markdown и без текста вне JSON.

Формат:
{
  "findings": [
    {
      "part": "строка — конкретная деталь (не «кузов»/«автомобиль» без уточнения)",
      "vehicle_side": "левая|правая|передняя|задняя|неопределено",
      "damage_type": "царапина|вмятина|разрыв|скол|деформация|трещина|потертость|неопределено",
      "severity": "minor|moderate|severe|undetermined",
      "confidence": 0.0,
      "comment": "кратко, что именно видно (явный признак повреждения)",
      "requires_human_review": false
    }
  ]
}
"""

_ALLOWED_VEHICLE_SIDE = {"левая", "правая", "передняя", "задняя", "неопределено"}
_ALLOWED_DAMAGE_TYPE = {
    "царапина",
    "вмятина",
    "разрыв",
    "скол",
    "деформация",
    "трещина",
    "потертость",
    "неопределено",
}
_ALLOWED_SEVERITY = {"minor", "moderate", "severe", "undetermined"}

# Слишком общие «детали» без привязки к узлу
_GENERIC_PART_TOKENS = frozenset(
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

# Явные признаки повреждения в тексте (часть + комментарий + тип)
_DAMAGE_EVIDENCE_TOKENS = (
    "царапина",
    "царапин",
    "вмятина",
    "вмятин",
    "трещина",
    "трещин",
    "скол",
    "сколы",
    "деформация",
    "деформаци",
    "потертость",
    "потёртость",
    "потертост",
    "разрыв",
    "коррозия",
    "ржавчин",
    "вытяжение",
    "лкп",
    "окраск",
    "краск",
    "разбит",
    "треснув",
    "поврежден",
    "повреждён",
    "дефект",
    "утоплен",
    "вдавлен",
)

_SPECULATION_RE = re.compile(
    r"возможно|вероятно|предположительно|предполага|может\s+быть|похоже\s+на|"
    r"не\s+исключ|сомнительно|на\s+вид|кажется",
    re.IGNORECASE,
)

_COMMENT_MIN_LEN = 8


def _extract_json_object(raw: str) -> dict[str, Any] | None:
    s = (raw or "").strip()
    if not s:
        return None

    fence = re.match(r"^```(?:json)?\s*([\s\S]*?)\s*```\s*$", s, re.IGNORECASE)
    if fence:
        s = fence.group(1).strip()

    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass

    start = s.find("{")
    if start < 0:
        return None
    depth = 0
    for i in range(start, len(s)):
        if s[i] == "{":
            depth += 1
        elif s[i] == "}":
            depth -= 1
            if depth == 0:
                chunk = s[start : i + 1]
                try:
                    obj = json.loads(chunk)
                    return obj if isinstance(obj, dict) else None
                except json.JSONDecodeError:
                    return None
    return None


def _new_vision_result(photo_documents_count: int) -> dict[str, Any]:
    return {
        "photo_documents_count": photo_documents_count,
        "analyzed_images_count": 0,
        "skipped_files": [],
        "photo_damages": [],
        "summary": {"total_findings": 0},
        "archive_stats": {
            "archives_seen": 0,
            "archives_with_extracted_images": 0,
            "total_members_extracted": 0,
        },
        "error_message": None,
        "warnings": [],
        "recommendations": [MSG_ZIP_RECOMMENDED],
        "extraction_trace": [],
        "archive_unpack_fatal": False,
        "archive_extraction_failed": False,
        "photo_analysis_blocked_reason": None,
        "vision_evidence_usable": False,
    }


def _resolve_document_path(document: Document) -> Path:
    storage = Path(settings.STORAGE_DIR)
    file_path = document.file_path or ""
    path = Path(file_path)
    if not path.is_absolute():
        normalized = file_path.replace("\\", "/").strip()
        if not normalized.startswith("storage/"):
            path = storage / path
    return path


def _filename_ext(filename: str | None) -> str:
    name = (filename or "").strip().lower()
    if "." not in name:
        return ""
    return name.rsplit(".", 1)[-1]


def _skip_entry(
    document: Document,
    reason: str,
    *,
    archive_member_name: str | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "document_id": int(getattr(document, "id", 0) or 0),
        "filename": str(getattr(document, "filename", "") or ""),
        "reason": reason,
    }
    if archive_member_name:
        row["archive_member_name"] = archive_member_name
    return row


def _image_to_jpeg_data_url(
    document: Document,
    path: Path,
    max_dim: int,
    jpeg_quality: int,
    *,
    log_label: str | None = None,
) -> str | None:
    try:
        with Image.open(path) as im:
            original_size = im.size
            im = im.convert("RGB")
            im.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            if im.size != original_size:
                logger.info(
                    "Vision: изображение сжато перед отправкой (%s document_id=%s, from=%sx%s, to=%sx%s)",
                    log_label or getattr(document, "filename", None),
                    getattr(document, "id", None),
                    original_size[0],
                    original_size[1],
                    im.size[0],
                    im.size[1],
                )
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
            b64 = base64.standard_b64encode(buf.getvalue()).decode("ascii")
            return f"data:image/jpeg;base64,{b64}"
    except Exception as e:
        logger.warning(
            "Vision: не удалось подготовить изображение (document_id=%s, label=%s, path=%s): %s",
            getattr(document, "id", None),
            log_label or getattr(document, "filename", None),
            path,
            e,
        )
        return None


def _normalize_finding(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None

    part = str(item.get("part") or "").strip()
    if len(part) <= 1:
        return None

    vehicle_side = str(item.get("vehicle_side") or "").strip().lower()
    if vehicle_side not in _ALLOWED_VEHICLE_SIDE:
        vehicle_side = "неопределено"

    damage_type = str(item.get("damage_type") or "").strip().lower()
    if damage_type not in _ALLOWED_DAMAGE_TYPE:
        damage_type = "неопределено"

    severity = str(item.get("severity") or "").strip().lower()
    if severity not in _ALLOWED_SEVERITY:
        severity = "undetermined"

    try:
        confidence = float(item.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0
    confidence = round(max(0.0, min(1.0, confidence)), 3)

    comment = str(item.get("comment") or "").strip()
    if len(comment) > 400:
        comment = comment[:399].rstrip() + "…"

    requires_human_review_raw = item.get("requires_human_review")
    if isinstance(requires_human_review_raw, bool):
        requires_human_review = requires_human_review_raw
    else:
        # Не раздувать флаг: жёсткий отбор делает пост-фильтр (_filter_vision_findings).
        requires_human_review = damage_type == "неопределено" or confidence < 0.5

    return {
        "part": part,
        "vehicle_side": vehicle_side,
        "damage_type": damage_type,
        "severity": severity,
        "confidence": confidence,
        "comment": comment,
        "requires_human_review": bool(requires_human_review),
    }


def _normalize_findings_result(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    raw = parsed.get("findings")
    if not isinstance(raw, list):
        # backward compatibility с более старым форматом
        raw = parsed.get("photo_damages")
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for x in raw:
        nx = _normalize_finding(x)
        if nx:
            out.append(nx)
    return out


def _is_poor_image_quality(image_path: Path) -> bool:
    """
    Эвристика «кадр непригоден»: слишком тёмный/светлый или слишком мелкий.
    В таком случае не сохраняем findings от модели (избегаем галлюцинаций).
    """
    try:
        with Image.open(image_path) as im:
            im = im.convert("L")
            im.thumbnail((400, 400))
            w, h = im.size
            if w < 20 or h < 20:
                return True
            mean = float(ImageStat.Stat(im).mean[0])
            if mean < 22.0:
                return True
            if mean > 252.0:
                return True
    except OSError:
        return True
    return False


def _part_word_tokens(part: str) -> set[str]:
    s = re.sub(r"[^\wа-яё]+", " ", part.lower(), flags=re.IGNORECASE)
    return {t for t in s.split() if len(t) > 1}


def _is_too_generic_part(part: str) -> bool:
    pl = part.strip().lower()
    if len(pl) < 2:
        return True
    exact_ban = {
        "кузов",
        "автомобиль",
        "машина",
        "авто",
        "тс",
        "часть",
        "деталь",
        "транспортное средство",
    }
    if pl.rstrip(".") in exact_ban:
        return True
    tokens = _part_word_tokens(part)
    if not tokens:
        return True
    if tokens <= _GENERIC_PART_TOKENS:
        return True
    return False


def _finding_evidence_blob(f: dict[str, Any]) -> str:
    return " ".join(
        [
            str(f.get("part") or ""),
            str(f.get("damage_type") or ""),
            str(f.get("comment") or ""),
        ]
    ).lower()


def _finding_has_damage_evidence(f: dict[str, Any]) -> bool:
    blob = _finding_evidence_blob(f)
    return any(tok in blob for tok in _DAMAGE_EVIDENCE_TOKENS)


def _comment_is_meaningless(comment: str) -> bool:
    c = comment.strip()
    if len(c) < _COMMENT_MIN_LEN:
        return True
    if re.fullmatch(r"[\W\d_]+", c, flags=re.UNICODE):
        return True
    low = c.lower()
    if low in ("нет", "не видно", "неясно", "—", "-", "н/д", "н/d", "отсутствует"):
        return True
    return False


def _filter_vision_findings(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Жёсткая пост-фильтрация ответа Vision: не доверять модели напрямую.
    Удаляет слабые, общие и спекулятивные записи; не добавляет новых.
    """
    out: list[dict[str, Any]] = []
    for f in findings:
        if not isinstance(f, dict):
            continue
        try:
            conf = float(f.get("confidence", 0.0))
        except (TypeError, ValueError):
            conf = 0.0
        if conf < 0.6:
            continue
        if str(f.get("damage_type") or "").strip().lower() == "неопределено":
            continue
        if f.get("requires_human_review") is True:
            continue
        part = str(f.get("part") or "").strip()
        if _is_too_generic_part(part):
            continue
        comment = str(f.get("comment") or "").strip()
        if _comment_is_meaningless(comment):
            continue
        if _SPECULATION_RE.search(part + " " + comment):
            continue
        if not _finding_has_damage_evidence(f):
            continue
        out.append(f)
    return out


def _run_vision_on_image_file(
    case_id: int,
    doc: Document,
    image_path: Path,
    *,
    vision_model: str,
    temperature: float,
    max_dim: int,
    jpeg_q: int,
    log_label: str,
) -> tuple[list[dict[str, Any]] | None, str | None]:
    """
    Один вызов Vision API по локальному файлу изображения.
    Возвращает (findings, None) или (None, reason) при ошибке подготовки/HTTP/JSON.
    """
    redacted_path = redact_image_for_vision(case_id, image_path)
    api_response: dict[str, Any] | None = None
    try:
        data_url = _image_to_jpeg_data_url(
            doc, redacted_path, max_dim=max_dim, jpeg_quality=jpeg_q, log_label=log_label
        )
        if not data_url:
            return None, "vision_error"

        store = get_memory_store() if settings.PII_USE_MEMORY_STORE else None
        session = None
        if store is None:
            session = SessionLocal()
            store = DbPiiMappingStore(session)
        try:
            safe_label = anonymize_filename(case_id, log_label or "", store)
        finally:
            if session is not None:
                session.close()

        instruction = (
            f"case_id={case_id}; document_id={doc.id}; label={safe_label}. "
            "Опиши только визуально наблюдаемые повреждения по этому изображению."
        )
        user_content: list[dict[str, Any]] = [
            {"type": "text", "text": instruction},
            {"type": "image_url", "image_url": {"url": data_url}},
        ]

        try:
            api_response = send_anonymized_multimodal(
                case_id,
                SYSTEM_PROMPT_VISION,
                user_content,
                model=vision_model,
                temperature=temperature,
            )
        except (ProxyAPIError, PiiLeakError, PrivacyConfigError) as e:
            logger.error(
                "[case_id=%s] Vision: ошибка модели (document_id=%s label=%s): %s",
                case_id,
                doc.id,
                log_label,
                type(e).__name__,
            )
            return None, "vision_error"
    finally:
        cleanup_redacted_temp(redacted_path, image_path)

    if not api_response:
        return None, "vision_error"

    raw_text = _response_text(api_response)
    parsed = _extract_json_object(raw_text)
    if not parsed:
        logger.error(
            "[case_id=%s] Vision: невалидный JSON (document_id=%s label=%s)",
            case_id,
            doc.id,
            log_label,
        )
        return None, "vision_error"

    normalized = _normalize_findings_result(parsed)
    raw_n = len(normalized)

    if _is_poor_image_quality(image_path):
        logger.info(
            "[case_id=%s] Vision findings filter: document_id=%s label=%s "
            "image_quality=poor raw=%s kept=0 removed=%s (ignored model output)",
            case_id,
            doc.id,
            log_label,
            raw_n,
            raw_n,
        )
        return [], None

    filtered = _filter_vision_findings(normalized)
    kept = len(filtered)
    removed = raw_n - kept
    logger.info(
        "[case_id=%s] Vision findings filter: document_id=%s label=%s raw=%s kept=%s removed=%s",
        case_id,
        doc.id,
        log_label,
        raw_n,
        kept,
        removed,
    )
    return filtered, None


def _response_text(api_response: dict[str, Any]) -> str:
    choices = api_response.get("choices") or []
    if not choices:
        return ""
    message = (choices[0] or {}).get("message") or {}
    content = message.get("content")
    if isinstance(content, list):
        parts = []
        for p in content:
            if isinstance(p, dict) and p.get("type") == "text":
                parts.append(str(p.get("text") or ""))
            elif isinstance(p, str):
                parts.append(p)
        return "\n".join(parts)
    return content if isinstance(content, str) else ""


def analyze_photos_with_gpt(case_id: int, photo_documents: list[Document]) -> dict[str, Any]:
    """
    Анализирует фото документов через Vision API. Результат для result_json['vision_analysis'].

    В запрос не передаются текстовые повреждения и не выполняется сверка фото с текстом.
    """
    result = _new_vision_result(photo_documents_count=len(photo_documents))
    archives_seen = 0
    archives_with_images = 0
    total_members = 0
    seen_rar_archive = False

    logger.info(
        "[case_id=%s] Vision: найдено photo_documents=%s",
        case_id,
        len(photo_documents),
    )
    max_dim = max(256, int(settings.VISION_MAX_IMAGE_DIMENSION))
    jpeg_q = max(40, min(100, int(settings.VISION_JPEG_QUALITY)))
    vision_model = (settings.PROXYAPI_VISION_MODEL or "").strip() or settings.PROXYAPI_MODEL
    temperature = float(settings.PROXYAPI_TEMPERATURE_PRIMARY)

    if not (settings.PROXYAPI_API_KEY or "").strip():
        logger.warning("[case_id=%s] Vision: пропуск — PROXYAPI_API_KEY не задан", case_id)
        for doc in photo_documents:
            result["skipped_files"].append(_skip_entry(doc, "vision_error"))
        result["error"] = "PROXYAPI_API_KEY not configured"
        result["photo_analysis_blocked_reason"] = "api_key_missing"
        result["error_message"] = "Визуальный анализ фото недоступен: не настроен ключ API."
        result["vision_evidence_usable"] = False
        return result

    vision_req_idx = 0

    def _throttle_before_vision_request() -> None:
        nonlocal vision_req_idx
        vision_req_idx += 1
        delay = float(settings.VISION_DELAY_BETWEEN_REQUESTS_SECONDS or 0)
        if vision_req_idx > 1 and delay > 0:
            logger.info(
                "[case_id=%s] Vision: пауза %.2f с перед запросом #%s (снижение частоты вызовов API)",
                case_id,
                delay,
                vision_req_idx,
            )
            time.sleep(delay)

    for doc in photo_documents:
        ext = _filename_ext(getattr(doc, "filename", None))

        if ext in ARCHIVE_EXTS:
            archives_seen += 1
            if ext == "rar":
                seen_rar_archive = True
            logger.info(
                "[case_id=%s] Vision: архив найден document_id=%s filename=%s type=%s",
                case_id,
                getattr(doc, "id", None),
                getattr(doc, "filename", None),
                ext,
            )
            extraction = extract_images_from_archive(doc, case_id)
            st = extraction.get("stats") if isinstance(extraction.get("stats"), dict) else {}
            trace_base = {
                "document_id": int(getattr(doc, "id", 0) or 0),
                "filename": str(getattr(doc, "filename", "") or ""),
                "archive_type": ext,
                "members_total": st.get("members_total"),
                "image_member_candidates": st.get("image_member_candidates"),
                "stats": st,
            }
            if not extraction.get("ok"):
                rc = extraction.get("reason_code") or "archive_extract_failed"
                result["archive_unpack_fatal"] = True
                result["skipped_files"].append(_skip_entry(doc, str(rc)))
                err_txt = extraction.get("error") or ""
                logger.error(
                    "Vision archive extraction failed: case_id=%s document_id=%s type=%s reason=%s detail=%s",
                    case_id,
                    getattr(doc, "id", None),
                    ext,
                    rc,
                    err_txt,
                )
                result["extraction_trace"].append(
                    {
                        **trace_base,
                        "outcome": "failed",
                        "reason_code": rc,
                        "error": err_txt,
                        "images_extracted": 0,
                    }
                )
                for w in extraction.get("warnings") or []:
                    if w and w not in result["warnings"]:
                        result["warnings"].append(w)
                continue

            temp_dir = extraction.get("temp_dir")
            images = extraction.get("images") or []
            if not images:
                rc_empty = extraction.get("reason_code") or "no_images_in_archive"
                result["skipped_files"].append(_skip_entry(doc, rc_empty))
                result["extraction_trace"].append(
                    {
                        **trace_base,
                        "outcome": "empty_images",
                        "reason_code": rc_empty,
                        "images_extracted": 0,
                    }
                )
                for w in extraction.get("warnings") or []:
                    if w and w not in result["warnings"]:
                        result["warnings"].append(w)
                if temp_dir:
                    shutil.rmtree(temp_dir, ignore_errors=True)
                continue

            archives_with_images += 1
            total_members += len(images)
            result["extraction_trace"].append(
                {
                    **trace_base,
                    "outcome": "ok",
                    "reason_code": None,
                    "images_extracted": len(images),
                    "members_skipped_count": len(extraction.get("skipped") or []),
                }
            )
            for w in extraction.get("warnings") or []:
                if w and w not in result["warnings"]:
                    result["warnings"].append(w)
            for m in extraction.get("skipped") or []:
                mn = m.get("member_name") if isinstance(m, dict) else None
                reason = (m.get("reason") if isinstance(m, dict) else None) or "archive_member_skipped"
                result["skipped_files"].append(
                    _skip_entry(doc, reason, archive_member_name=str(mn) if mn else None)
                )

            try:
                for img in images:
                    member = str(img.get("member_name") or "")
                    ipath = img.get("path")
                    if not member or not isinstance(ipath, Path):
                        continue
                    label = f"{doc.filename}::{member}"
                    _throttle_before_vision_request()
                    findings, err = _run_vision_on_image_file(
                        case_id,
                        doc,
                        ipath,
                        vision_model=vision_model,
                        temperature=temperature,
                        max_dim=max_dim,
                        jpeg_q=jpeg_q,
                        log_label=label,
                    )
                    if err or findings is None:
                        result["skipped_files"].append(
                            _skip_entry(doc, err or "vision_error", archive_member_name=member)
                        )
                        continue
                    result["photo_damages"].append(
                        {
                            "document_id": int(doc.id or 0),
                            "filename": str(doc.filename or ""),
                            "source_type": "archive_image",
                            "archive_member_name": member,
                            "findings": findings,
                        }
                    )
                    result["analyzed_images_count"] += 1
            finally:
                if temp_dir:
                    shutil.rmtree(temp_dir, ignore_errors=True)
            continue

        if ext not in PHOTO_EXTS:
            result["skipped_files"].append(_skip_entry(doc, "unsupported_extension"))
            continue

        p = _resolve_document_path(doc)
        if not p.is_file():
            result["skipped_files"].append(_skip_entry(doc, "file_not_found"))
            continue

        _throttle_before_vision_request()
        findings, err = _run_vision_on_image_file(
            case_id,
            doc,
            p,
            vision_model=vision_model,
            temperature=temperature,
            max_dim=max_dim,
            jpeg_q=jpeg_q,
            log_label=str(doc.filename or ""),
        )
        if err or findings is None:
            result["skipped_files"].append(_skip_entry(doc, err or "vision_error"))
            continue

        result["photo_damages"].append(
            {
                "document_id": int(doc.id or 0),
                "filename": str(doc.filename or ""),
                "source_type": "single_image",
                "findings": findings,
            }
        )
        result["analyzed_images_count"] += 1

    result["archive_stats"]["archives_seen"] = archives_seen
    result["archive_stats"]["archives_with_extracted_images"] = archives_with_images
    result["archive_stats"]["total_members_extracted"] = total_members

    total_findings = sum(
        len(item.get("findings") or [])
        for item in result["photo_damages"]
        if isinstance(item, dict)
    )
    result["summary"]["total_findings"] = total_findings

    n_analyzed = int(result["analyzed_images_count"] or 0)
    result["vision_evidence_usable"] = n_analyzed > 0

    if result.get("archive_unpack_fatal") and n_analyzed == 0:
        result["photo_analysis_blocked_reason"] = "archive_extraction"
        result["error_message"] = f"{MSG_ARCHIVE_NOT_ANALYZED} {MSG_RAR_FALLBACK}"
        if seen_rar_archive:
            for line in (MSG_ZIP_RECOMMENDED, MSG_RAR_FALLBACK):
                if line not in result["warnings"]:
                    result["warnings"].append(line)
    elif archives_seen > 0 and archives_with_images == 0 and n_analyzed == 0 and not result.get(
        "archive_unpack_fatal"
    ):
        result["photo_analysis_blocked_reason"] = "no_images_in_archives"
        result["error_message"] = MSG_NO_IMAGES_IN_ARCHIVES
    elif n_analyzed == 0 and not result.get("error_message"):
        result["photo_analysis_blocked_reason"] = "no_images_analyzed"
        result["error_message"] = (
            "Изображения не были проанализированы (нет подходящих фото или ошибка обработки)."
        )

    if n_analyzed > 0:
        result["error_message"] = None
        result["photo_analysis_blocked_reason"] = None

    result["archive_extraction_failed"] = bool(result.get("archive_unpack_fatal"))

    logger.info(
        "[case_id=%s] Vision: analyzed_images=%s archives=%s skipped=%s total_findings=%s "
        "evidence_usable=%s blocked=%s",
        case_id,
        result["analyzed_images_count"],
        archives_seen,
        len(result["skipped_files"]),
        total_findings,
        result["vision_evidence_usable"],
        result.get("photo_analysis_blocked_reason"),
    )
    return result
