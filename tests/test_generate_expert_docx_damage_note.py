# -*- coding: utf-8 -*-
from __future__ import annotations

import unittest

from app.services.reporting.generate_expert_docx import (
    _basename_short,
    _collect_primenenie_note_for_export_row,
    _fix_mojibake_filename,
    _format_one_source_note,
)


class TestDamageTableNoteColumn(unittest.TestCase):
    def test_mojibake_utf8_as_latin1(self) -> None:
        good = "Отчёт эксперта.pdf"
        bad = good.encode("utf-8").decode("latin-1")
        self.assertEqual(_fix_mojibake_filename(bad), good)

    def test_basename_strips_storage(self) -> None:
        self.assertEqual(
            _basename_short(r"d:\proj\storage\cases\12\Заключение.pdf"),
            "Заключение.pdf",
        )

    def test_archive_arrow_format(self) -> None:
        self.assertEqual(
            _format_one_source_note("photos.zip", "IMG_001.jpg"),
            "photos.zip -> IMG_001.jpg",
        )

    def test_note_single_pdf(self) -> None:
        part = "Капот"
        rj = {
            "damage_table": {
                "rows": [
                    {
                        "part_name": part,
                        "damage_description": "вмятина",
                        "source_filename": "storage/cases/1/Заключение.pdf",
                    }
                ]
            },
            "document_classification": {"documents": []},
            "text_extraction": {"documents": []},
        }
        row = {
            "part_name": part,
            "damage_description": "вмятина",
            "source_filename": "",
            "row_no": 1,
        }
        note = _collect_primenenie_note_for_export_row(row, rj)
        self.assertEqual(note, "Заключение.pdf")

    def test_note_photo_and_multi_sources(self) -> None:
        part = "Дверь"
        rj = {
            "damage_table": {
                "rows": [
                    {
                        "part_name": part,
                        "damage_description": "царапина",
                        "source_filename": "фото_1.jpg",
                    },
                    {
                        "part_name": part,
                        "damage_description": "другое",
                        "source_filenames": ["акт.pdf", "схема.pdf"],
                        "archive_member_name": "",
                    },
                ]
            },
            "document_classification": {"documents": []},
            "text_extraction": {"documents": []},
        }
        row = {"part_name": part, "damage_description": "царапина", "row_no": 1}
        note = _collect_primenenie_note_for_export_row(row, rj)
        self.assertIn("фото_1.jpg", note)
        self.assertIn("акт.pdf", note)
        self.assertIn("схема.pdf", note)
        self.assertIn("; ", note)

    def test_note_loose_raw_row_when_gpt_expands_part_name(self) -> None:
        """GPT длиннее сырой строки: лучшее нестрогое совпадение с damage_table."""
        rj = {
            "damage_table": {
                "rows": [
                    {
                        "part_name": "Бампер передний",
                        "damage_description": "скол",
                        "source_filename": "акт.pdf",
                    }
                ]
            },
            "document_classification": {"documents": []},
            "text_extraction": {"documents": []},
        }
        row = {
            "part_name": "Элемент кузова передний бампер",
            "damage_description": "скол",
            "row_no": 1,
        }
        note = _collect_primenenie_note_for_export_row(row, rj)
        self.assertEqual(note, "акт.pdf")

    def test_note_single_damage_source_document_fallback(self) -> None:
        """Единственный damage_sources — указать его, если строку не к чему привязать."""
        rj = {
            "analysis_routing": {"damage_sources": [{"document_id": 5}]},
            "document_classification": {
                "documents": [{"document_id": 5, "filename": "storage/cases/1/Заключение.pdf"}]
            },
            "text_extraction": {"documents": []},
            "damage_table": {"rows": []},
            "question_1_analysis": {"normalized_damages": []},
        }
        row = {"part_name": "Неизвестная деталь", "damage_description": "дефект", "row_no": 1}
        note = _collect_primenenie_note_for_export_row(row, rj)
        self.assertEqual(note, "Заключение.pdf")

    def test_note_fallback_question_1_analysis_gpt_style_part(self) -> None:
        """GPT-строка без source_*; сырая таблица не сопоставляется — источники из Q1 analysis."""
        rj = {
            "damage_table": {
                "rows": [
                    {
                        "part_name": "дверь перед. лев.",
                        "damage_description": "вмятина",
                        "source_filename": "Заключение_А.pdf",
                    }
                ]
            },
            "question_1_analysis": {
                "normalized_damages": [
                    {
                        "part": "Дверь передняя левая",
                        "damage_type": "вмятина",
                        "sources": ["Заключение_А.pdf"],
                        "descriptions": ["вмятина"],
                    }
                ]
            },
            "document_classification": {"documents": []},
            "text_extraction": {"documents": []},
        }
        row = {
            "part_name": "Дверь кузова передняя левая",
            "damage_description": "вмятина",
            "row_no": 1,
        }
        note = _collect_primenenie_note_for_export_row(row, rj)
        self.assertEqual(note, "Заключение_А.pdf")

    def test_note_archive_member(self) -> None:
        part = "Бампер"
        rj = {
            "damage_table": {
                "rows": [
                    {
                        "part_name": part,
                        "damage_description": "скол",
                        "source_filename": "C:/x/storage/y/photos.zip",
                        "archive_member_name": "folder/IMG_002.jpg",
                    }
                ]
            },
            "document_classification": {"documents": []},
            "text_extraction": {"documents": []},
        }
        row = {"part_name": part, "row_no": 1}
        note = _collect_primenenie_note_for_export_row(row, rj)
        self.assertEqual(note, "photos.zip -> folder/IMG_002.jpg")


if __name__ == "__main__":
    unittest.main()
