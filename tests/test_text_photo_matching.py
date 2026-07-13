# -*- coding: utf-8 -*-
from __future__ import annotations

import unittest

from app.services.parsing.text_photo_matching import (
    build_text_photo_matching,
    client_phrase_for_match_row,
    enhance_photo_only_description,
    lookup_text_photo_row,
    normalize_vehicle_zone,
    score_text_photo_match,
)


class TestTextPhotoMatching(unittest.TestCase):
    def test_normalize_vehicle_zone_front_left_wing(self) -> None:
        z = normalize_vehicle_zone("крыло переднее левое")
        self.assertEqual(z["side"], "левая")
        self.assertIn("front", z["area_group"])

    def test_score_high_when_zone_and_type_align(self) -> None:
        td = {"part": "передний бампер", "damage_type": "скол", "description": "ЛКП"}
        fd = {
            "part": "бампер передний",
            "vehicle_side": "передняя",
            "damage_type": "скол",
            "confidence": 0.85,
            "comment": "Скол лакокрасочного покрытия на бампере",
            "filename": "IMG_1234.jpg",
        }
        r = score_text_photo_match(td, fd)
        self.assertGreaterEqual(r["score"], 0.45)
        self.assertFalse(r.get("matched_by_filename"))

    def test_filename_boost_krylo_left(self) -> None:
        td = {
            "part": "крыло переднее левое",
            "damage_type": "вмятина",
            "description": "вмятина",
        }
        fd = {
            "part": "крыло переднее",
            "vehicle_side": "левая",
            "damage_type": "вмятина",
            "confidence": 0.72,
            "comment": "Вмятина на переднем крыле слева по кузову",
            "filename": "krylo_left_1.jpg",
        }
        r0 = score_text_photo_match(td, {**fd, "filename": "IMG_9999.jpg"})
        r1 = score_text_photo_match(td, fd)
        self.assertGreater(r1["score"], r0["score"])
        self.assertTrue(r1.get("matched_by_filename"))
        self.assertGreaterEqual(r1.get("filename_bonus", 0), 0.30)

    def test_client_phrase_with_filename_hint(self) -> None:
        row = {
            "match_status": "visual_match",
            "matched_by_filename": True,
            "matched_photo_documents": [{"filename": "x.zip -> a.jpg"}],
        }
        s = client_phrase_for_match_row(row)
        self.assertIn("x.zip -> a.jpg", s)
        self.assertIn("фото:", s.lower())

    def test_side_contradiction_low_score(self) -> None:
        td = {"part": "дверь передняя левая", "damage_type": "вмятина", "description": ""}
        fd = {
            "part": "дверь передняя",
            "vehicle_side": "правая",
            "damage_type": "вмятина",
            "confidence": 0.9,
            "comment": "Вмятина на передней двери справа видна четко",
        }
        r = score_text_photo_match(td, fd)
        self.assertLess(r["score"], 0.35)
        self.assertIn("противоречие", r["reason"])

    def test_build_matching_insufficient_when_vision_error(self) -> None:
        rj = {
            "question_1_gpt": {
                "normalized_damages": [
                    {"part": "капот", "damage_type": "вмятина", "description": ""},
                ]
            },
            "vision_analysis": {"error": "fail", "analyzed_images_count": 0},
        }
        out = build_text_photo_matching(rj)
        tpm = out["text_photo_matching"]
        self.assertEqual(len(tpm["rows"]), 1)
        self.assertEqual(tpm["rows"][0]["match_status"], "insufficient_photo_evidence")
        self.assertIn("text_photo_matching_debug", out)

    def test_build_matching_message_when_archive_not_extracted(self) -> None:
        rj = {
            "question_1_gpt": {
                "normalized_damages": [
                    {"part": "капот", "damage_type": "вмятина", "description": ""},
                ]
            },
            "vision_analysis": {
                "analyzed_images_count": 0,
                "photo_damages": [],
                "photo_analysis_blocked_reason": "archive_extraction",
                "error_message": "Фотографии не были проанализированы, так как архив не удалось распаковать.",
            },
        }
        out = build_text_photo_matching(rj)
        row = out["text_photo_matching"]["rows"][0]
        self.assertIn("не удалось распаковать", row["photo_evidence_summary"].lower())
        self.assertEqual(row.get("photo_analysis_blocked_reason"), "archive_extraction")

    def test_visual_match_row_and_photo_only(self) -> None:
        rj = {
            "question_1_gpt": {
                "normalized_damages": [
                    {"part": "капот", "damage_type": "вмятина", "description": ""},
                ]
            },
            "vision_analysis": {
                "analyzed_images_count": 1,
                "photo_damages": [
                    {
                        "document_id": 10,
                        "filename": "a.jpg",
                        "findings": [
                            {
                                "part": "капот",
                                "vehicle_side": "передняя",
                                "damage_type": "вмятина",
                                "severity": "moderate",
                                "confidence": 0.88,
                                "comment": "Вмятина на капоте в передней части",
                            },
                            {
                                "part": "подкрылок передний левый",
                                "vehicle_side": "левая",
                                "damage_type": "деформация",
                                "severity": "moderate",
                                "confidence": 0.82,
                                "comment": "Деформация подкрылка видна по краю колёсной арки",
                            },
                        ],
                    }
                ],
            },
        }
        out = build_text_photo_matching(rj)
        tpm = out["text_photo_matching"]
        self.assertEqual(tpm["rows"][0]["match_status"], "visual_match")
        self.assertGreaterEqual(tpm["summary"]["photo_only_findings_count"], 1)
        dbg = out["text_photo_matching_debug"]
        self.assertGreater(dbg["candidate_pairs_tested"], 0)

    def test_lookup_row(self) -> None:
        tpm = {
            "rows": [
                {
                    "part": "капот",
                    "damage_type_text": "вмятина",
                    "description_text": "",
                    "match_status": "visual_match",
                    "match_confidence": 0.9,
                    "matched_photo_documents": [
                        {"document_id": 1, "filename": "snap.jpg"},
                    ],
                    "photo_evidence_summary": "x",
                    "requires_human_review": False,
                    "matched_by_filename": False,
                }
            ]
        }
        hit = lookup_text_photo_row("капот", "вмятина", tpm)
        self.assertIsNotNone(hit)
        phrase = client_phrase_for_match_row(hit or {})
        self.assertIn("snap.jpg", phrase.lower())


class TestEnhancePhotoOnlyDescription(unittest.TestCase):
    def test_bans_ukazano_in_output(self) -> None:
        s = enhance_photo_only_description(
            {
                "part": "блок фары",
                "damage_type": "разрыв",
                "vehicle_side": "передняя",
                "comment": "указано разрушение блока фары",
            }
        )
        low = s.lower()
        self.assertNotIn("указано", low)
        self.assertNotIn("видно", low)
        self.assertNotIn("наблюдается", low)
        self.assertIn("блок фары", low)

    def test_expands_short_damage_type(self) -> None:
        s = enhance_photo_only_description(
            {
                "part": "капот",
                "damage_type": "деформация",
                "vehicle_side": "неопределено",
                "comment": "",
            }
        )
        self.assertIn("деформация", s.lower())
        self.assertIn("формы", s.lower())

    def test_adds_side_when_missing_from_part(self) -> None:
        s = enhance_photo_only_description(
            {
                "part": "подкрылок",
                "damage_type": "деформация",
                "vehicle_side": "левая",
                "comment": "изменение формы по краю",
            }
        )
        self.assertIn("левая сторона", s.lower())


if __name__ == "__main__":
    unittest.main()
