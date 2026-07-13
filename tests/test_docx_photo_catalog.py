# -*- coding: utf-8 -*-
from __future__ import annotations

import unittest

from app.services.reporting.docx_photo_catalog import (
    build_block3_catalog_lines,
    format_block3_line_for_photo_entry,
    photo_entry_display_label,
)


class TestDocxPhotoCatalog(unittest.TestCase):
    def test_display_label_archive(self) -> None:
        self.assertEqual(
            photo_entry_display_label(
                {"filename": "a.zip", "archive_member_name": "in/x.jpg"}
            ),
            "a.zip -> in/x.jpg",
        )

    def test_block3_line_confident(self) -> None:
        line = format_block3_line_for_photo_entry(
            "IMG_1.jpg",
            {
                "part": "Фара передняя правая",
                "damage_type": "разрушение",
                "comment": "отрыв креплений",
                "confidence": 0.9,
                "requires_human_review": False,
            },
        )
        self.assertIn("IMG_1.jpg", line)
        self.assertIn("Фара", line)

    def test_block3_line_low_confidence(self) -> None:
        line = format_block3_line_for_photo_entry(
            "IMG_2.jpg",
            {
                "part": "фара",
                "damage_type": "вмятина",
                "confidence": 0.3,
            },
        )
        self.assertIn("не удалось однозначно определить", line.lower())

    def test_build_block3_from_result_json(self) -> None:
        rj = {
            "vision_analysis": {
                "photo_damages": [
                    {
                        "filename": "shot.jpg",
                        "findings": [
                            {
                                "part": "Бампер передний",
                                "damage_type": "царапина",
                                "comment": "локально",
                                "confidence": 0.85,
                            }
                        ],
                    }
                ]
            }
        }
        lines = build_block3_catalog_lines(rj)
        self.assertEqual(len(lines), 1)
        self.assertIn("shot.jpg", lines[0])


if __name__ == "__main__":
    unittest.main()
