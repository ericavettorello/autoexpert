"""
Сервис извлечения текста из документов.

- Поддержка PDF (pypdf), при недостатке текста — OCR (pytesseract + pdf2image).
- Поддержка DOCX (python-docx).
- Ошибки OCR не ломают pipeline, обрабатываются через warnings.
"""

import os
import shutil
from pathlib import Path
from typing import Any

import pytesseract
from docx import Document as DocxDocument
from pdf2image import convert_from_path
from pypdf import PdfReader

from app.core.logger import get_logger

logger = get_logger(__name__)

SUPPORTED_FILE_TYPES = {"pdf", "docx"}
# Распаковка архивов в пайплайне не выполняется — только PDF/DOCX.
ARCHIVE_EXTENSIONS = frozenset({"zip", "rar", "7z"})
_PDF_MIN_TEXT_LENGTH = 20


def _resolve_tesseract_executable() -> str | None:
    """
    Путь к tesseract: TESSERACT_CMD из .env, если файл существует; иначе tesseract из PATH.
    В Docker (Linux) Windows-путь из .env недоступен — используется /usr/bin/tesseract из образа.
    """
    from app.core.config import settings

    configured = (settings.TESSERACT_CMD or os.getenv("TESSERACT_CMD") or "").strip()
    if configured:
        try:
            p = Path(configured)
            if p.is_file():
                return str(p.resolve())
        except OSError:
            pass
    resolved = shutil.which("tesseract")
    if resolved:
        if configured:
            logger.info(
                "TESSERACT_CMD=%r недоступен в этой среде — используем tesseract из PATH: %s",
                configured,
                resolved,
            )
        return resolved
    return None


def _apply_tesseract_cmd() -> None:
    cmd = _resolve_tesseract_executable()
    if cmd:
        pytesseract.pytesseract.tesseract_cmd = cmd


_apply_tesseract_cmd()


def normalize_file_type(filename: str, file_type: str | None = None) -> str:
    """
    Определяет нормализованный тип файла.
    Приоритет:
    1. file_type из БД (или из MIME: берётся суффикс после "/")
    2. расширение файла
    """
    if file_type:
        ft = file_type.lower().strip().replace(".", "")
        if "/" in ft:
            ft = ft.split("/")[-1]
        if ft in SUPPORTED_FILE_TYPES:
            return ft
    suffix = Path(filename).suffix.lower().replace(".", "")
    return suffix if suffix in SUPPORTED_FILE_TYPES else ""


def _poppler_bin_dir_from_which() -> str | None:
    resolved = shutil.which("pdftoppm")
    if not resolved:
        return None
    return str(Path(resolved).resolve().parent)


def _resolve_poppler_dir_for_pdf2image() -> tuple[bool, str | None]:
    """
    Каталог Poppler для pdf2image.convert_from_path(poppler_path=...).
    Если POPPLER_PATH задан, но там нет бинарника (частый случай: Windows-путь
    в .env при запуске api/celery в Linux-Docker, где установлен poppler-utils),
    используем pdftoppm из PATH.
    """
    from app.core.config import settings

    configured = (settings.POPPLER_PATH or os.getenv("POPPLER_PATH") or "").strip()
    exe = "pdftoppm.exe" if os.name == "nt" else "pdftoppm"
    if configured:
        bin_dir = Path(configured)
        candidate = bin_dir / exe
        if candidate.is_file():
            return True, str(bin_dir.resolve())
        for sub in ("bin", "Library/bin", "library/bin"):
            alt = bin_dir / sub / exe
            if alt.is_file():
                return True, str(alt.parent.resolve())

    fallback = _poppler_bin_dir_from_which()
    if fallback:
        if configured:
            logger.info(
                "POPPLER_PATH=%r не содержит pdftoppm для этой ОС — используем из PATH: %s",
                configured,
                fallback,
            )
        return True, fallback
    return False, None


def extract_text_with_ocr(file_path: Path, document_id: Any = None) -> tuple[str, list[str]]:
    warnings: list[str] = []
    text_chunks: list[str] = []

    path = Path(file_path)
    doc_tag = f"document_id={document_id} " if document_id is not None else ""

    tess_exe = _resolve_tesseract_executable()
    if not tess_exe:
        msg = (
            "OCR skipped: Tesseract not found (TESSERACT_CMD is not a valid file on this OS "
            "and `tesseract` is not in PATH)."
        )
        logger.warning("%s%s", doc_tag, msg)
        return "", [msg]
    pytesseract.pytesseract.tesseract_cmd = tess_exe

    ok, poppler_dir = _resolve_poppler_dir_for_pdf2image()
    if not ok:
        msg = (
            "OCR failed because Poppler is not available: pdftoppm not found. "
            "Set POPPLER_PATH in .env to the Poppler bin directory (e.g. "
            "C:\\Program Files\\poppler-25.12.0\\Library\\bin) or add Poppler to PATH."
        )
        logger.warning("%s%s", doc_tag, msg)
        return "", [msg]

    log_poppler = poppler_dir or "PATH"
    logger.info("%sOCR started for PDF: %s (poppler_path=%s)", doc_tag, path.name, log_poppler)

    kwargs: dict[str, Any] = {}
    if poppler_dir:
        kwargs["poppler_path"] = poppler_dir

    try:
        images = convert_from_path(str(path), **kwargs)
    except Exception as e:
        err_s = str(e).lower()
        poppler_missing = "poppler" in err_s or "page count" in err_s or "pdftoppm" in err_s
        if poppler_missing:
            msg = (
                "OCR failed because Poppler is missing or not in PATH "
                f"(configure POPPLER_PATH or install Poppler). Detail: {e}"
            )
            logger.warning("%s%s", doc_tag, msg)
            return "", [msg]
        logger.exception("%sOCR conversion error: %s", doc_tag, e)
        return "", [f"OCR conversion error: {e}"]

    try:
        for image in images:
            text = pytesseract.image_to_string(image, lang="rus+eng") or ""
            if text.strip():
                text_chunks.append(text)
    except Exception as e:
        logger.exception("%sOCR extraction error (Tesseract): %s", doc_tag, e)
        return "", [f"OCR extraction error: {e}"]

    full_text = "\n".join(text_chunks).strip()

    if not full_text:
        warnings.append("OCR did not return readable text")
        logger.warning("%sOCR finished but no readable text", doc_tag)
    else:
        logger.info(
            "%sOCR finished: %s page(s), merged text length=%s",
            doc_tag,
            len(images),
            len(full_text),
        )

    return full_text, warnings


def extract_text_from_pdf(file_path: Path, document_id: Any = None) -> tuple[str, list[str]]:
    """
    Извлекает текст из PDF:
    1. Сначала пытается читать текстовый слой через pypdf
    2. Если текста мало — запускает OCR
    """
    warnings: list[str] = []
    text_chunks: list[str] = []
    path = Path(file_path)
    doc_tag = f"[document_id={document_id}] " if document_id is not None else ""

    try:
        reader = PdfReader(path)
        for page in reader.pages:
            page_text = page.extract_text() or ""
            if page_text.strip():
                text_chunks.append(page_text)
    except Exception as e:
        logger.warning("%sОшибка чтения PDF %s: %s", doc_tag, path.name, e)
        return "", [f"Ошибка чтения PDF: {e}"]

    full_text = "\n".join(text_chunks).strip()

    # Если текстового слоя достаточно — используем его
    if len(full_text) >= _PDF_MIN_TEXT_LENGTH:
        logger.info(
            "%sPDF extractable text found: length=%s (threshold=%s), file=%s",
            doc_tag,
            len(full_text),
            _PDF_MIN_TEXT_LENGTH,
            path.name,
        )
        return full_text, warnings

    logger.info(
        "%sPDF extractable text too short (%s chars); OCR fallback, file=%s",
        doc_tag,
        len(full_text),
        path.name,
    )
    warnings.append("PDF does not contain extractable text, OCR may be required")

    # Пытаемся OCR
    ocr_text, ocr_warnings = extract_text_with_ocr(path, document_id=document_id)

    if ocr_text and len(ocr_text.strip()) >= _PDF_MIN_TEXT_LENGTH:
        warnings.append("Text extracted via OCR")
        return ocr_text, warnings

    warnings.extend(ocr_warnings)
    return full_text, warnings


def extract_text_from_docx(file_path: Path) -> tuple[str, list[str]]:
    """
    Извлекает текст из DOCX (все параграфы).
    Возвращает: (text, warnings).
    """
    warnings: list[str] = []
    path = Path(file_path)
    try:
        doc = DocxDocument(path)
        paragraphs = [p.text for p in doc.paragraphs if p.text and p.text.strip()]
        full_text = "\n".join(paragraphs).strip()
    except Exception as e:
        return "", [f"Ошибка чтения DOCX: {e}"]
    if not full_text:
        warnings.append("DOCX does not contain readable paragraph text")
    return full_text, warnings


def extract_text_from_single_document(
    document: Any,
    storage_dir: str | Path | None = None,
) -> dict[str, Any]:
    """
    Извлекает текст из одного документа.

    Ожидается, что document имеет поля: id, filename, file_path, file_type.
    file_path может быть относительным — тогда используется storage_dir.
    Ошибки обрабатываются по документу (один плохой файл не ломает пайплайн).
    """
    if storage_dir is None:
        from app.core.config import settings
        storage_dir = settings.STORAGE_DIR
    storage = Path(storage_dir)

    document_id = getattr(document, "id", None)
    filename = getattr(document, "filename", "") or ""
    file_path = getattr(document, "file_path", "") or ""
    file_type_raw = getattr(document, "file_type", None)

    file_type = normalize_file_type(filename, file_type_raw)
    path = Path(file_path)
    if not path.is_absolute():
        normalized = (file_path or "").replace("\\", "/").strip()
        if not normalized.startswith("storage/"):
            path = storage / path

    result: dict[str, Any] = {
        "document_id": document_id,
        "filename": filename,
        "file_type": file_type,
        "text": "",
        "is_text_extracted": False,
        "warnings": [],
    }

    try:
        if not path.is_file():
            result["warnings"] = [f"File not found: {path}"]
            return result

        suffix = Path(filename).suffix.lower().lstrip(".")
        if suffix in ARCHIVE_EXTENSIONS:
            result["warnings"] = [
                "Архив (ZIP/RAR/7z): текст не извлекается — архивы не распаковываются. "
                "Загрузите заключение эксперта, акт, калькуляцию и т.п. отдельными файлами PDF или DOCX."
            ]
            return result

        if file_type == "pdf":
            text, warnings = extract_text_from_pdf(path, document_id=document_id)
        elif file_type == "docx":
            text, warnings = extract_text_from_docx(path)
        else:
            result["warnings"] = ["Unsupported file type"]
            return result

        result["text"] = text
        result["warnings"] = warnings
        result["is_text_extracted"] = bool(text.strip())
        return result

    except FileNotFoundError:
        result["warnings"] = [f"File not found: {path}"]
        return result
    except Exception as exc:
        result["warnings"] = [f"Text extraction error: {str(exc)}"]
        return result


def extract_text_from_documents(
    documents: list[Any],
    storage_dir: str | Path | None = None,
) -> list[dict[str, Any]]:
    """
    Извлекает текст из списка документов.

    Возвращает список словарей:
    [
      {
        "document_id": 1,
        "filename": "акт_осмотра.pdf",
        "file_type": "pdf",
        "text": "...",
        "is_text_extracted": True,
        "warnings": []
      }
    ]
    Обработка ошибок по каждому документу — один сбой не останавливает остальные.
    """
    if storage_dir is None:
        from app.core.config import settings
        storage_dir = settings.STORAGE_DIR

    results: list[dict[str, Any]] = []
    for document in documents:
        item = extract_text_from_single_document(document, storage_dir)
        results.append(item)
    return results
