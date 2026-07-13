from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from app.core.config import settings
from app.services.files.archive_photo_extractor import extract_images_from_archive


class TestArchivePhotoExtractor(unittest.TestCase):
    def test_path_api_returns_jpeg_paths(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            inner = td_path / "a.jpg"
            Image.new("RGB", (10, 10), color=(100, 100, 100)).save(inner, format="JPEG")
            zip_path = td_path / "p.zip"
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.write(inner, "folder/x.jpeg")

            with patch.object(settings, "STORAGE_DIR", td):
                out = extract_images_from_archive(zip_path, 501)

            self.assertIsInstance(out, list)
            self.assertEqual(len(out), 1)
            self.assertTrue(str(out[0]).lower().endswith(".jpeg"))

    def test_document_api_uses_vision_tmp_and_reason_no_images(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            zip_path = td_path / "only_txt.zip"
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("a.txt", "x")

            doc = SimpleNamespace(
                id=77,
                case_id=502,
                filename="only_txt.zip",
                file_path=str(zip_path),
            )
            with patch.object(settings, "STORAGE_DIR", td):
                res = extract_images_from_archive(doc, 502)

            self.assertTrue(res.get("ok"))
            self.assertEqual(res.get("reason_code"), "no_images_in_archive")
            self.assertEqual(res.get("images"), [])

    def test_document_corrupt_zip_archive_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            bad = td_path / "bad.zip"
            bad.write_bytes(b"not-a-zip-content")

            doc = SimpleNamespace(
                id=78,
                case_id=503,
                filename="bad.zip",
                file_path=str(bad),
            )
            with patch.object(settings, "STORAGE_DIR", td):
                res = extract_images_from_archive(doc, 503)

        self.assertFalse(res.get("ok"))
        self.assertEqual(res.get("reason_code"), "bad_zip")


if __name__ == "__main__":
    unittest.main()
