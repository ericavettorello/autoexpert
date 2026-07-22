# -*- coding: utf-8 -*-
"""
Поведение vision_analysis по сценариям архивов (ожидаемые поля result_json).

Сценарии:
1) ZIP с корректными JPG — analyzed_images_count > 0, extraction_trace outcome ok.
2) RAR с корректными JPG — при наличии unrar; иначе тест может быть пропущен.
3) Повреждённый архив — bad_zip / bad_rar, archive_unpack_fatal, error_message.
4) Архив без изображений — no_images_in_archive, photo_analysis_blocked_reason no_images_in_archives.
"""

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


def _patch_extract_ok(path_to_image: Path, tmp_root: Path) -> dict:
    return {
        "ok": True,
        "images": [{"member_name": "inner/x.jpg", "path": path_to_image}],
        "temp_dir": tmp_root,
        "skipped": [],
        "stats": {
            "archive_type": "rar",
            "members_total": 1,
            "image_member_candidates": 1,
            "images_extracted": 1,
        },
        "warnings": [],
        "error": None,
        "reason_code": None,
    }


class TestVisionArchiveScenarios(unittest.TestCase):
    def _fake_vision_response(self) -> dict:
        return {
            "choices": [
                {
                    "message": {
                        "content": (
                            '{"findings":[{"part":"бампер","vehicle_side":"передняя",'
                            '"damage_type":"скол","severity":"minor","confidence":0.85,'
                            '"comment":"скол лкп на бампере виден","requires_human_review":false}]}'
                        )
                    }
                }
            ]
        }

    def test_scenario_1_zip_with_jpg(self) -> None:
        """Ожидаемо: analyzed_images_count >= 1, vision_evidence_usable True, trace ok."""
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            img = td_path / "a.jpg"
            Image.new("RGB", (80, 60), color=(200, 200, 200)).save(img, format="JPEG")
            zpath = td_path / "photos.zip"
            with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.write(img, "shot.jpg")

            docs = [
                SimpleNamespace(id=1, filename="photos.zip", file_path=str(zpath), case_id=1),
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
                    return_value=self._fake_vision_response(),
                ),
            ):
                out = analyze_photos_with_gpt(case_id=201, photo_documents=docs)

        self.assertGreaterEqual(out["analyzed_images_count"], 1)
        self.assertTrue(out.get("vision_evidence_usable"))
        self.assertEqual(out["archive_stats"]["archives_seen"], 1)
        self.assertEqual(out["archive_stats"]["archives_with_extracted_images"], 1)
        traces = out.get("extraction_trace") or []
        self.assertTrue(any(t.get("outcome") == "ok" for t in traces))

    def test_scenario_2_rar_success_path_mocked(self) -> None:
        """RAR: успешная распаковка (мок extractor) — аналог сценария с корректным RAR."""
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            img = td_path / "inner.jpg"
            Image.new("RGB", (80, 60), color=(100, 100, 200)).save(img, format="JPEG")
            arc_path = td_path / "p.rar"
            arc_path.write_bytes(b"dummy")
            fake_root = td_path / "extracted"
            fake_root.mkdir()

            docs = [
                SimpleNamespace(id=10, filename="p.rar", file_path=str(arc_path), case_id=10),
            ]
            with (
                patch.object(settings, "PROXYAPI_API_KEY", "x"),
                patch.object(settings, "PII_USE_MEMORY_STORE", True),
                patch(
                    "app.services.llm.vision_damage_analysis.extract_images_from_archive",
                    return_value=_patch_extract_ok(img, fake_root),
                ),
                patch(
                    "app.services.llm.vision_damage_analysis.redact_image_for_vision",
                    side_effect=lambda case_id, path: Path(path),
                ),
                patch(
                    "app.services.llm.vision_damage_analysis.send_anonymized_multimodal",
                    return_value=self._fake_vision_response(),
                ),
            ):
                out = analyze_photos_with_gpt(case_id=204, photo_documents=docs)

        self.assertGreaterEqual(out["analyzed_images_count"], 1)
        self.assertTrue(out.get("vision_evidence_usable"))

    def test_scenario_3_corrupt_zip(self) -> None:
        """Повреждённый ZIP: распаковка не удалась, понятная причина, не «мало фото»."""
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "bad.zip"
            bad.write_bytes(b"not-a-zip")
            docs = [
                SimpleNamespace(id=2, filename="bad.zip", file_path=str(bad), case_id=2),
            ]
            with patch.object(settings, "PROXYAPI_API_KEY", "x"):
                out = analyze_photos_with_gpt(case_id=202, photo_documents=docs)

        self.assertEqual(out["analyzed_images_count"], 0)
        self.assertFalse(out.get("vision_evidence_usable"))
        self.assertTrue(out.get("archive_unpack_fatal"))
        self.assertEqual(out.get("photo_analysis_blocked_reason"), "archive_extraction")
        self.assertIn("не удалось распаковать", (out.get("error_message") or "").lower())
        skipped = {str(x.get("reason") or "") for x in (out.get("skipped_files") or [])}
        self.assertIn("bad_zip", skipped)

    def test_scenario_4_zip_no_images(self) -> None:
        """Только txt внутри ZIP — не fatal, отдельная причина."""
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            zpath = td_path / "only_txt.zip"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("a.txt", "hello")

            docs = [
                SimpleNamespace(id=3, filename="only_txt.zip", file_path=str(zpath), case_id=3),
            ]
            with patch.object(settings, "PROXYAPI_API_KEY", "x"):
                out = analyze_photos_with_gpt(case_id=203, photo_documents=docs)

        self.assertEqual(out["analyzed_images_count"], 0)
        self.assertFalse(out.get("archive_unpack_fatal"))
        self.assertEqual(out.get("photo_analysis_blocked_reason"), "no_images_in_archives")


if __name__ == "__main__":
    unittest.main()
