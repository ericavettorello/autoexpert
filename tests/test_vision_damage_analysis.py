from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from app.core.config import settings
from app.services.llm.vision_damage_analysis import analyze_photos_with_gpt


class TestVisionDamageAnalysis(unittest.TestCase):
    def test_no_api_key_soft_skip(self) -> None:
        docs = [
            SimpleNamespace(id=1, filename="photo1.jpg", file_path="missing/photo1.jpg"),
            SimpleNamespace(id=2, filename="pack.zip", file_path="missing/pack.zip"),
        ]
        with patch.object(settings, "PROXYAPI_API_KEY", ""):
            result = analyze_photos_with_gpt(case_id=100, photo_documents=docs)

        self.assertEqual(result["photo_documents_count"], 2)
        self.assertEqual(result["analyzed_images_count"], 0)
        self.assertEqual(result["summary"]["total_findings"], 0)
        self.assertEqual(len(result["skipped_files"]), 2)
        self.assertTrue(all(x["reason"] == "vision_error" for x in result["skipped_files"]))
        self.assertIn("error", result)

    def test_mixed_single_image_zip_and_txt(self) -> None:
        fake_response = {
            "choices": [
                {
                    "message": {
                        "content": (
                            '{"findings":[{"part":"передний бампер","vehicle_side":"передняя",'
                            '"damage_type":"царапина","severity":"minor","confidence":0.82,'
                            '"comment":"видны поверхностные следы","requires_human_review":false}]}'
                        )
                    }
                }
            ]
        }

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            img_path = td_path / "car.jpg"
            Image.new("RGB", (120, 80), color=(200, 20, 20)).save(img_path, format="JPEG")

            inner = td_path / "_inner.jpg"
            # Достаточная яркость, чтобы эвристика качества не обнуляла findings
            Image.new("RGB", (60, 40), color=(120, 120, 120)).save(inner, format="JPEG")
            zip_path = td_path / "photos.zip"
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.write(inner, "inner/shot.jpg")

            note_path = td_path / "note.txt"
            note_path.write_text("x", encoding="utf-8")

            docs = [
                SimpleNamespace(id=10, filename="car.jpg", file_path=str(img_path)),
                SimpleNamespace(id=11, filename="photos.zip", file_path=str(zip_path)),
                SimpleNamespace(id=12, filename="note.txt", file_path=str(note_path)),
            ]

            with (
                patch.object(settings, "PROXYAPI_API_KEY", "x"),
                patch.object(settings, "PII_USE_MEMORY_STORE", True),
                patch(
                    "app.services.llm.vision_damage_analysis.redact_image_for_vision",
                    side_effect=lambda case_id, path: Path(path),
                ),
                patch(
                    "app.services.llm.vision_damage_analysis.send_anonymized_multimodal",
                    return_value=fake_response,
                ),
            ):
                result = analyze_photos_with_gpt(case_id=101, photo_documents=docs)

        self.assertEqual(result["photo_documents_count"], 3)
        self.assertEqual(result["analyzed_images_count"], 2)
        self.assertEqual(result["summary"]["total_findings"], 2)
        self.assertEqual(len(result["photo_damages"]), 2)
        by_id = {x["document_id"]: x for x in result["photo_damages"]}
        self.assertEqual(by_id[10]["source_type"], "single_image")
        self.assertEqual(by_id[11]["source_type"], "archive_image")
        self.assertEqual(by_id[11]["archive_member_name"], "inner/shot.jpg")
        reasons = {x["reason"] for x in result["skipped_files"]}
        self.assertIn("unsupported_extension", reasons)

    def test_empty_zip_no_images(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            zip_path = td_path / "empty.zip"
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("readme.txt", "no photos")

            docs = [SimpleNamespace(id=20, filename="empty.zip", file_path=str(zip_path))]

            with patch.object(settings, "PROXYAPI_API_KEY", "x"):
                result = analyze_photos_with_gpt(case_id=102, photo_documents=docs)

        self.assertEqual(result["analyzed_images_count"], 0)
        self.assertEqual(len(result["photo_damages"]), 0)
        self.assertTrue(any(x.get("reason") == "no_images_in_archive" for x in result["skipped_files"]))


if __name__ == "__main__":
    unittest.main()
