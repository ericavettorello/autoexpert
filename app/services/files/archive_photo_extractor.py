"""
Безопасное извлечение изображений из ZIP/RAR для vision-слоя.

Распаковка только во временный каталог, защита от path traversal, лимиты размера и числа файлов.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any, overload

from app.core.config import settings
from app.core.logger import get_logger
from app.models.document import Document
from app.services.parsing.detect_document_type import ARCHIVE_EXTS

# Из архива в vision — только растровые jpg/png (без webp/pdf и пр.).
ARCHIVE_IMAGE_EXTS = frozenset({"jpg", "jpeg", "png"})

logger = get_logger(__name__)

# Лимиты (защита от zip-bomb и перегрузки)
MAX_ARCHIVE_MEMBERS_TO_INSPECT = 2000
MAX_IMAGE_FILES_TO_EXTRACT = 200
MAX_TOTAL_UNPACK_BYTES = 500 * 1024 * 1024  # 500 MiB суммарно по извлечённым файлам
MAX_SINGLE_MEMBER_BYTES = 50 * 1024 * 1024  # один файл в архиве

_IGNORE_DIR_NAMES = frozenset({"__macosx"})
_IGNORE_FILE_NAMES = frozenset({".ds_store", "thumbs.db", "desktop.ini"})


def _resolve_document_path(document: Document) -> Path:
    storage = Path(settings.STORAGE_DIR)
    file_path = document.file_path or ""
    path = Path(file_path)
    if not path.is_absolute():
        normalized = file_path.replace("\\", "/").strip()
        if not normalized.startswith("storage/"):
            path = storage / path
    return path


def _safe_member_path(member_name: str, dest_root: Path) -> Path | None:
    """
    Возвращает безопасный путь для записи внутри dest_root или None, если путь опасен.
    """
    if not member_name or "\x00" in member_name:
        return None
    # Нормализуем как POSIX-путь внутри архива
    norm = member_name.replace("\\", "/").strip()
    if norm.startswith("/") or ".." in Path(norm).parts:
        return None
    if any(p.startswith("..") for p in Path(norm).parts):
        return None
    candidate = (dest_root / norm).resolve()
    root = dest_root.resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    return candidate


def _should_ignore_member(member_name: str) -> bool:
    lower = member_name.lower().replace("\\", "/")
    parts = [p for p in lower.split("/") if p]
    if any(p in _IGNORE_DIR_NAMES for p in parts):
        return True
    base = parts[-1] if parts else ""
    if base in _IGNORE_FILE_NAMES:
        return True
    if base.startswith("._"):
        return True
    return False


def _is_image_member_name(member_name: str) -> bool:
    if _should_ignore_member(member_name):
        return False
    ext = ""
    if "." in member_name:
        ext = member_name.rsplit(".", 1)[-1].lower().strip()
    return ext in ARCHIVE_IMAGE_EXTS


def _vision_case_tmp_root(case_id: int) -> Path:
    root = Path(settings.STORAGE_DIR) / "tmp" / f"vision_case_{case_id}"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _safe_subdirectory_key(label: str, max_len: int = 80) -> str:
    raw = (label or "").strip() or "archive"
    safe = re.sub(r"[^\w\-. а-яёА-ЯЁ0-9]+", "_", raw, flags=re.UNICODE)
    safe = safe.strip("._") or "archive"
    if len(safe) > max_len:
        digest = hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()[:8]
        safe = f"{safe[: max_len - 9]}_{digest}"
    return safe


def _document_archive_subdir(document: Document) -> str:
    doc_id = int(getattr(document, "id", 0) or 0)
    name_key = _safe_subdirectory_key(document.filename or "archive")
    return f"arc_doc_{doc_id}_{name_key}"


def _path_archive_subdir(file_path: Path, subdirectory_label: str) -> str:
    label = _safe_subdirectory_key(subdirectory_label or file_path.stem or "archive")
    resolved = str(file_path.resolve())
    h = hashlib.sha256(resolved.encode("utf-8", errors="replace")).hexdigest()[:12]
    return f"arc_path_{label}_{h}"


def _extract_zip_images(archive_path: Path, dest_root: Path) -> dict[str, Any]:
    images: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    total_bytes = 0
    members_total = 0
    image_candidates = 0
    try:
        zf = zipfile.ZipFile(archive_path, "r")
    except (zipfile.BadZipFile, OSError) as e:
        logger.error("Vision archive extraction failed (ZIP open): %s", e)
        return {
            "ok": False,
            "images": [],
            "skipped": [],
            "stats": {
                "archive_type": "zip",
                "members_total": 0,
                "image_member_candidates": 0,
                "images_extracted": 0,
            },
            "error": str(e),
            "reason_code": "bad_zip",
        }

    try:
        infos = zf.infolist()
    except (zipfile.BadZipFile, OSError) as e:
        zf.close()
        logger.error("Vision archive extraction failed (ZIP list): %s", e)
        return {
            "ok": False,
            "images": [],
            "skipped": [],
            "stats": {
                "archive_type": "zip",
                "members_total": 0,
                "image_member_candidates": 0,
                "images_extracted": 0,
            },
            "error": str(e),
            "reason_code": "bad_zip",
        }

    members_total = len(infos)
    for info in infos:
        name = info.filename
        if name.endswith("/"):
            continue
        if _is_image_member_name(name):
            image_candidates += 1

    inspected = 0
    try:
        for info in infos:
            inspected += 1
            if inspected > MAX_ARCHIVE_MEMBERS_TO_INSPECT:
                logger.warning(
                    "Архив ZIP: превышен лимит просмотра записей (%s), остальное пропущено",
                    MAX_ARCHIVE_MEMBERS_TO_INSPECT,
                )
                break
            name = info.filename
            if name.endswith("/"):
                continue
            if not _is_image_member_name(name):
                continue
            if info.file_size > MAX_SINGLE_MEMBER_BYTES:
                skipped.append({"member_name": name, "reason": "member_too_large"})
                continue
            if total_bytes + info.file_size > MAX_TOTAL_UNPACK_BYTES:
                skipped.append({"member_name": name, "reason": "archive_total_size_limit"})
                break
            if len(images) >= MAX_IMAGE_FILES_TO_EXTRACT:
                skipped.append({"member_name": name, "reason": "too_many_images"})
                break

            out_path = _safe_member_path(name, dest_root)
            if out_path is None:
                skipped.append({"member_name": name, "reason": "unsafe_path"})
                continue
            out_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                with zf.open(info, "r") as src, open(out_path, "wb") as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
                total_bytes += out_path.stat().st_size
                images.append({"member_name": name, "path": out_path})
            except (zipfile.BadZipFile, OSError, RuntimeError) as e:
                skipped.append({"member_name": name, "reason": f"member_corrupt_or_unreadable:{e}"})
                continue
    finally:
        zf.close()

    logger.info(
        "ZIP archive: members=%s image_candidates=%s extracted=%s skipped=%s path=%s",
        members_total,
        image_candidates,
        len(images),
        len(skipped),
        archive_path,
    )

    return {
        "ok": True,
        "images": images,
        "skipped": skipped,
        "stats": {
            "archive_type": "zip",
            "members_total": members_total,
            "image_member_candidates": image_candidates,
            "images_extracted": len(images),
        },
        "error": None,
        "reason_code": None,
    }


def _extract_rar_images(archive_path: Path, dest_root: Path) -> dict[str, Any]:
    try:
        import rarfile  # type: ignore[import-untyped]
    except ImportError:
        logger.error("RAR: пакет rarfile не установлен; извлечение RAR недоступно")
        return {
            "ok": False,
            "images": [],
            "skipped": [],
            "stats": {
                "archive_type": "rar",
                "members_total": 0,
                "image_member_candidates": 0,
                "images_extracted": 0,
            },
            "error": "rarfile not installed",
            "reason_code": "archive_not_supported",
        }

    rf = None
    try:
        rf = rarfile.RarFile(archive_path)
    except rarfile.RarCannotExec as e:
        logger.warning("RAR: нет исполняемого unrar в PATH: %s", e)
        return {
            "ok": False,
            "images": [],
            "skipped": [],
            "stats": {
                "archive_type": "rar",
                "members_total": 0,
                "image_member_candidates": 0,
                "images_extracted": 0,
            },
            "error": "RAR requires unrar tool in system PATH (apt: unrar-free or unrar)",
            "reason_code": "archive_not_supported",
        }
    except (rarfile.BadRarFile, OSError) as e:
        logger.error("Vision archive extraction failed (RAR open): %s", e)
        return {
            "ok": False,
            "images": [],
            "skipped": [],
            "stats": {
                "archive_type": "rar",
                "members_total": 0,
                "image_member_candidates": 0,
                "images_extracted": 0,
            },
            "error": str(e),
            "reason_code": "bad_rar",
        }

    infos: list[Any] = []
    try:
        infos = rf.infolist()
    except (rarfile.BadRarFile, OSError) as e:
        logger.warning("RAR infolist() failed, fallback to iteration: %s", e)
        try:
            infos = list(rf)
        except (rarfile.BadRarFile, OSError, TypeError, ValueError) as e2:
            try:
                rf.close()
            except Exception:
                pass
            logger.error("Vision archive extraction failed (RAR list): %s", e2)
            return {
                "ok": False,
                "images": [],
                "skipped": [],
                "stats": {
                    "archive_type": "rar",
                    "members_total": 0,
                    "image_member_candidates": 0,
                    "images_extracted": 0,
                },
                "error": str(e2),
                "reason_code": "bad_rar",
            }

    members_total = len(infos)
    image_candidates = 0
    for info in infos:
        name = getattr(info, "filename", None) or getattr(info, "fname", "") or ""
        if name.endswith("/"):
            continue
        if _is_image_member_name(name):
            image_candidates += 1

    images: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    total_bytes = 0
    inspected = 0

    try:
        for info in infos:
            inspected += 1
            if inspected > MAX_ARCHIVE_MEMBERS_TO_INSPECT:
                break
            name = getattr(info, "filename", None) or getattr(info, "fname", "") or ""
            if name.endswith("/"):
                continue
            if not _is_image_member_name(name):
                continue
            size = int(getattr(info, "file_size", 0) or 0)
            if size > MAX_SINGLE_MEMBER_BYTES:
                skipped.append({"member_name": name, "reason": "member_too_large"})
                continue
            if total_bytes + size > MAX_TOTAL_UNPACK_BYTES:
                skipped.append({"member_name": name, "reason": "archive_total_size_limit"})
                break
            if len(images) >= MAX_IMAGE_FILES_TO_EXTRACT:
                skipped.append({"member_name": name, "reason": "too_many_images"})
                break

            out_path = _safe_member_path(name, dest_root)
            if out_path is None:
                skipped.append({"member_name": name, "reason": "unsafe_path"})
                continue
            out_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                with rf.open(info) as src, open(out_path, "wb") as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
                total_bytes += out_path.stat().st_size
                images.append({"member_name": name, "path": out_path})
            except (rarfile.BadRarFile, OSError, RuntimeError) as ex:
                skipped.append({"member_name": name, "reason": f"member_corrupt_or_unreadable:{ex}"})
                continue
    finally:
        try:
            rf.close()
        except Exception:
            pass

    logger.info(
        "RAR archive: members=%s image_candidates=%s extracted=%s skipped=%s path=%s",
        members_total,
        image_candidates,
        len(images),
        len(skipped),
        archive_path,
    )

    return {
        "ok": True,
        "images": images,
        "skipped": skipped,
        "stats": {
            "archive_type": "rar",
            "members_total": members_total,
            "image_member_candidates": image_candidates,
            "images_extracted": len(images),
        },
        "error": None,
        "reason_code": None,
    }


def _extract_by_extension(archive_path: Path, ext: str, dest_root: Path) -> dict[str, Any]:
    if ext == "zip":
        return _extract_zip_images(archive_path, dest_root)
    if ext == "rar":
        return _extract_rar_images(archive_path, dest_root)
    return {
        "ok": False,
        "images": [],
        "skipped": [],
        "stats": {
            "archive_type": ext,
            "members_total": 0,
            "image_member_candidates": 0,
            "images_extracted": 0,
        },
        "error": f"archive extension .{ext} not implemented",
        "reason_code": "archive_not_supported",
    }


@overload
def extract_images_from_archive(document: Document, case_id: int | None = None) -> dict[str, Any]: ...


@overload
def extract_images_from_archive(
    file_path: Path,
    case_id: int,
    *,
    subdirectory_label: str | None = None,
) -> list[Path]: ...


def extract_images_from_archive(
    source: Document | Path,
    case_id: int | None = None,
    *,
    subdirectory_label: str | None = None,
) -> dict[str, Any] | list[Path]:
    """
    Document: полный ответ с temp_dir под storage/tmp/vision_case_{case_id}/…

    Path: список путей к изображениям (пустой список при ошибке или отсутствии jpg/png).

    Возвращаемые reason_code для dict:
      - archive_error — битый/недочитанный архив и пр.
      - no_images_in_archive
      - archive_not_supported
    """
    if isinstance(source, Path):
        return _extract_images_from_archive_path_impl(source, case_id, subdirectory_label)
    return _extract_images_from_archive_document_impl(source, case_id)


def _extract_images_from_archive_path_impl(
    file_path: Path,
    case_id: int | None,
    subdirectory_label: str | None,
) -> list[Path]:
    if case_id is None:
        logger.error("extract_images_from_archive(Path): не передан case_id")
        return []
    path = file_path
    fn = path.name.strip().lower()
    ext = fn.rsplit(".", 1)[-1] if "." in fn else ""
    label = subdirectory_label or path.stem or "archive"
    dest_root = _vision_case_tmp_root(case_id) / _path_archive_subdir(path, label)

    if ext not in ARCHIVE_EXTS:
        return []
    if ext == "7z":
        return []
    if not path.is_file():
        return []

    dest_root.mkdir(parents=True, exist_ok=True)
    try:
        result = _extract_by_extension(path.resolve(), ext, dest_root)
        if not result.get("ok"):
            shutil.rmtree(dest_root, ignore_errors=True)
            return []
        images = result.get("images") or []
        if not images:
            shutil.rmtree(dest_root, ignore_errors=True)
            return []
        n = len(images)
        logger.info("Archive extracted: %s images found", n)
        return [row["path"] for row in images if isinstance(row.get("path"), Path)]
    except Exception as e:
        logger.exception("extract_images_from_archive(Path): %s", e)
        shutil.rmtree(dest_root, ignore_errors=True)
        return []


def _extract_images_from_archive_document_impl(
    document: Document,
    case_id: int | None,
) -> dict[str, Any]:
    """
    Распаковать изображения из архива во временный каталог.

    Возвращает:
      - ok: успех извлечения (может быть True и images пуст — тогда смотрите reason_code)
      - images: [{"member_name", "path"}, ...]
      - temp_dir: корень папки извлечения (удалить после использования вызывающим кодом)
      - skipped: пропущенные члены архива с причиной
      - warnings: строки предупреждений
      - error: текст фатальной ошибки (битый архив, неподдерживаемый формат)
      - reason_code: archive_error | no_images_in_archive | archive_not_supported | ...
    """
    warnings: list[str] = []
    cid = int(case_id if case_id is not None else getattr(document, "case_id", 0) or 0)

    ext = ""
    fn = (document.filename or "").strip().lower()
    if "." in fn:
        ext = fn.rsplit(".", 1)[-1]

    if ext not in ARCHIVE_EXTS:
        return {
            "ok": False,
            "images": [],
            "temp_dir": None,
            "skipped": [],
            "warnings": warnings,
            "error": "not an archive extension",
            "reason_code": "unsupported_extension",
        }

    if ext == "7z":
        return {
            "ok": False,
            "images": [],
            "temp_dir": None,
            "skipped": [],
            "warnings": warnings,
            "error": "7z is not supported in this build",
            "reason_code": "archive_not_supported",
        }

    path = _resolve_document_path(document)
    if not path.is_file():
        return {
            "ok": False,
            "images": [],
            "temp_dir": None,
            "skipped": [],
            "warnings": warnings,
            "error": "archive file not found",
            "reason_code": "file_not_found",
        }

    dest_root = _vision_case_tmp_root(cid) / _document_archive_subdir(document)
    dest_root.mkdir(parents=True, exist_ok=True)

    try:
        result = _extract_by_extension(path, ext, dest_root)

        if not result.get("ok"):
            shutil.rmtree(dest_root, ignore_errors=True)
            rc = result.get("reason_code") or "archive_extract_failed"
            err = result.get("error") or "extraction failed"
            logger.error("Vision archive extraction failed: type=%s reason=%s detail=%s", ext, rc, err)
            return {
                "ok": False,
                "images": [],
                "temp_dir": None,
                "skipped": result.get("skipped") or [],
                "stats": result.get("stats"),
                "warnings": warnings,
                "error": err,
                "reason_code": rc,
            }

        images = result.get("images") or []
        member_skipped = result.get("skipped") or []
        st = result.get("stats") or {}
        if member_skipped:
            warnings.append(
                f"пропущено записей архива: {len(member_skipped)} (лимиты/путь/повреждённые элементы)"
            )
        if ext == "rar":
            warnings.append(
                "Формат RAR поддерживается ограниченно; для архивов с фото рекомендуется ZIP."
            )

        if not images:
            shutil.rmtree(dest_root, ignore_errors=True)
            logger.warning(
                "Архив прочитан, изображений JPG/PNG не найдено: members=%s candidates=%s",
                st.get("members_total"),
                st.get("image_member_candidates"),
            )
            return {
                "ok": True,
                "images": [],
                "temp_dir": None,
                "skipped": member_skipped,
                "stats": st,
                "warnings": warnings,
                "error": None,
                "reason_code": "no_images_in_archive",
            }

        logger.info("Archive extracted: %s images found", len(images))
        return {
            "ok": True,
            "images": images,
            "temp_dir": dest_root,
            "skipped": member_skipped,
            "stats": st,
            "warnings": warnings,
            "error": None,
            "reason_code": None,
        }
    except Exception as e:
        logger.exception("extract_images_from_archive: неожиданная ошибка: %s", e)
        shutil.rmtree(dest_root, ignore_errors=True)
        return {
            "ok": False,
            "images": [],
            "temp_dir": None,
            "skipped": [],
            "warnings": warnings,
            "error": str(e),
            "reason_code": "archive_error",
        }
