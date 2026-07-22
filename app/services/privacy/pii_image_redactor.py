"""Локальное закрытие PII на изображениях перед Vision API."""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Any

from app.core.logger import get_logger

logger = get_logger(__name__)

_PII_OCR_RE = re.compile(
    r"("
    r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"
    r"|(?:\+7|8)[\s\-]?\d{3}[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}"
    r"|[АВЕКМНОРСТУХABEKMHOPCTYX]\d{3}[АВЕКМНОРСТУХABEKMHOPCTYX]{2}\d{2,3}"
    r"|[A-HJ-NPR-Z0-9]{17}"
    r")",
    re.IGNORECASE,
)


def _blur_rect(img: Any, x: int, y: int, w: int, h: int, pad: int = 4) -> None:
    import cv2

    h_img, w_img = img.shape[:2]
    x0 = max(0, x - pad)
    y0 = max(0, y - pad)
    x1 = min(w_img, x + w + pad)
    y1 = min(h_img, y + h + pad)
    if x1 <= x0 or y1 <= y0:
        return
    roi = img[y0:y1, x0:x1]
    if roi.size == 0:
        return
    k = max(15, (min(x1 - x0, y1 - y0) // 2) | 1)
    img[y0:y1, x0:x1] = cv2.GaussianBlur(roi, (k, k), 0)


def redact_image_for_vision(case_id: int, image_path: str | Path) -> Path:
    """
    Создать временную JPEG-копию с закрытыми лицами, QR, госномерами (эвристика)
    и OCR-bbox с признаками PII. Исходный файл не изменяется.
    Вызывающий обязан удалить временный файл после запроса.
    """
    src = Path(image_path)
    try:
        import cv2
        import numpy as np
    except ImportError:
        logger.warning(
            "[case_id=%s] opencv недоступен — Vision без pixel-redaction path=%s",
            case_id,
            src.name,
        )
        return src

    data = np.fromfile(str(src), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        logger.warning("[case_id=%s] не удалось прочитать изображение для redaction", case_id)
        return src

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    redactions = 0

    # Faces (Haar)
    try:
        cascade_path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        face_cascade = cv2.CascadeClassifier(cascade_path)
        faces = face_cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(30, 30))
        for (x, y, w, h) in faces:
            _blur_rect(img, int(x), int(y), int(w), int(h), pad=8)
            redacted += 1
    except Exception as e:
        logger.info("[case_id=%s] face detection skipped: %s", case_id, type(e).__name__)

    # QR codes
    try:
        detector = cv2.QRCodeDetector()
        ok, points = False, None
        _data, points, _ = detector.detectAndDecode(gray)
        if points is not None:
            pts = points.astype(int).reshape(-1, 2)
            x0, y0 = pts.min(axis=0)
            x1, y1 = pts.max(axis=0)
            _blur_rect(img, int(x0), int(y0), int(x1 - x0), int(y1 - y0), pad=6)
            redacted += 1
    except Exception:
        pass

    # Bottom band plate heuristic (conservative — only lower 22% strip, mid-center)
    try:
        h_img, w_img = img.shape[:2]
        y0 = int(h_img * 0.78)
        x0 = int(w_img * 0.2)
        x1 = int(w_img * 0.8)
        band = gray[y0:h_img, x0:x1]
        # look for bright rectangular contours roughly plate-like
        thr = cv2.adaptiveThreshold(
            band, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 5
        )
        contours, _ = cv2.findContours(thr, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for cnt in contours:
            bx, by, bw, bh = cv2.boundingRect(cnt)
            aspect = bw / max(bh, 1)
            if 2.5 <= aspect <= 6.0 and bw > w_img * 0.12 and bh > h_img * 0.015:
                _blur_rect(img, x0 + bx, y0 + by, bw, bh, pad=4)
                redacted += 1
                break  # one plate candidate
    except Exception:
        pass

    # OCR text boxes with PII patterns (optional, may be slow)
    try:
        import pytesseract
        from pytesseract import Output

        ocr = pytesseract.image_to_data(img, lang="rus+eng", output_type=Output.DICT)
        n = len(ocr.get("text") or [])
        for i in range(n):
            txt = (ocr["text"][i] or "").strip()
            if not txt or not _PII_OCR_RE.search(txt):
                continue
            conf = float(ocr.get("conf", ["0"])[i] or 0)
            if conf < 40:
                continue
            x, y, w, h = int(ocr["left"][i]), int(ocr["top"][i]), int(ocr["width"][i]), int(ocr["height"][i])
            _blur_rect(img, x, y, w, h, pad=3)
            redacted += 1
    except Exception as e:
        logger.info("[case_id=%s] OCR redaction skipped: %s", case_id, type(e).__name__)

    fd, tmp_name = tempfile.mkstemp(prefix=f"ae_redact_{case_id}_", suffix=".jpg")
    os.close(fd)
    out_path = Path(tmp_name)
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    if not ok:
        out_path.unlink(missing_ok=True)
        return src
    buf.tofile(str(out_path))
    logger.info(
        "[case_id=%s] vision image redacted regions=%s tmp=%s",
        case_id,
        redacted,
        out_path.name,
    )
    return out_path


def cleanup_redacted_temp(path: Path | str | None, original: Path | str | None = None) -> None:
    if path is None:
        return
    p = Path(path)
    if original is not None and Path(original).resolve() == p.resolve():
        return
    try:
        if p.is_file() and p.name.startswith("ae_redact_"):
            p.unlink(missing_ok=True)
    except OSError:
        pass
