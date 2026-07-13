# -*- coding: utf-8 -*-
"""Тесты нормализации повреждений для экспорта DOCX."""

from __future__ import annotations

import unittest

from app.services.reporting.damage_export_normalize import (
    assign_row_numbers_export_rows,
    build_export_damage_rows,
    clean_damage_description,
    compute_damage_metrics,
    dedupe_question2_enumeration,
    looks_like_calculation_or_junk_row,
    normalize_damage_description,
    strip_servicing_words_damage_description,
)
from app.services.reporting.generate_expert_docx import _collect_primenenie_note_for_export_row


class TestDamageExportNormalize(unittest.TestCase):
    def test_normalize_truncates_money_and_ill(self) -> None:
        t = normalize_damage_description(
            "Деформация лкп. Илл. 5–6. Сумма 197 713.00 100 795.00 код 9008F4"
        )
        self.assertNotIn("197", t)
        self.assertNotIn("9008F4", t)
        self.assertLessEqual(len(t), 180)

    def test_normalize_stops_at_itogo(self) -> None:
        t = normalize_damage_description("вмятина лкп. Итого по калькуляции 50000")
        self.assertNotIn("калькуляции", t.lower())

    def test_junk_row_detected(self) -> None:
        self.assertTrue(
            looks_like_calculation_or_junk_row("9008F4", "197 713.00 100 795.00")
        )
        self.assertFalse(
            looks_like_calculation_or_junk_row("Капот", "вмятины, деформация лкп")
        )

    def test_build_export_prefers_gpt(self) -> None:
        rj = {
            "question_1_gpt": {
                "normalized_damages": [
                    {
                        "part": "Капот передний",
                        "damage_type": "деформация",
                        "description": "вмятина лкп",
                    }
                ],
                "final_answer": "x",
                "summary": {"total_damages": 1},
            },
            "damage_table": {
                "rows": [
                    {
                        "part_name": "Мусор",
                        "damage_description": "9008F4 197713.00",
                        "expert_comment": "-",
                    }
                ]
            },
        }
        rows = build_export_damage_rows(rj)
        self.assertEqual(len(rows), 1)
        self.assertIn("Капот", rows[0]["part_name"])

    def test_build_export_gpt_row_carries_source_filenames_from_question_1_analysis(self) -> None:
        rj = {
            "document_classification": {
                "documents": [{"document_id": 1, "filename": "storage/cases/1/Заключение.pdf"}]
            },
            "text_extraction": {"documents": []},
            "question_1_analysis": {
                "normalized_damages": [
                    {
                        "part": "Капот передний",
                        "damage_type": "деформация",
                        "sources": [1],
                        "descriptions": ["вмятина лкп"],
                    }
                ]
            },
            "question_1_gpt": {
                "normalized_damages": [
                    {
                        "part": "Капот передний",
                        "damage_type": "деформация",
                        "description": "вмятина лкп",
                    }
                ],
                "final_answer": "x",
                "summary": {"total_damages": 1},
            },
            "damage_table": {"rows": []},
        }
        rows = build_export_damage_rows(rj)
        self.assertEqual(len(rows), 1)
        self.assertListEqual(rows[0].get("source_filenames") or [], ["storage/cases/1/Заключение.pdf"])
        numbered = assign_row_numbers_export_rows(rows)
        note = _collect_primenenie_note_for_export_row(numbered[0], rj)
        self.assertEqual(note, "Заключение.pdf")

    def test_build_export_question_1_analysis_branch_carries_sources(self) -> None:
        rj = {
            "document_classification": {
                "documents": [{"document_id": 2, "filename": "акт_осмотра.pdf"}]
            },
            "text_extraction": {"documents": []},
            "question_1_analysis": {
                "normalized_damages": [
                    {
                        "part": "Дверь передняя левая",
                        "damage_type": "вмятина",
                        "sources": [2],
                        "descriptions": ["вмятина на двери"],
                    }
                ]
            },
            "damage_table": {"rows": []},
        }
        rows = build_export_damage_rows(rj)
        self.assertEqual(len(rows), 1)
        self.assertListEqual(rows[0].get("source_filenames") or [], ["акт_осмотра.pdf"])

    def test_build_export_merges_two_damages_same_part_one_row(self) -> None:
        rj = {
            "question_1_gpt": {
                "normalized_damages": [
                    {
                        "part": "Передний бампер",
                        "damage_type": "деформация",
                        "description": "вмятина",
                    },
                    {
                        "part": "бампер передний",
                        "damage_type": "сколы",
                        "description": "ЛКП",
                    },
                ],
                "final_answer": "x",
                "summary": {"total_damages": 2},
            },
            "damage_table": {"rows": []},
            "question_1_analysis": {"normalized_damages": []},
        }
        rows = build_export_damage_rows(rj)
        self.assertEqual(len(rows), 1)
        self.assertIn("бампер", rows[0]["part_name"].lower())
        d = (rows[0].get("damage_description") or "").lower()
        self.assertTrue("деформац" in d or "вмятин" in d)
        self.assertTrue("скол" in d or "лкп" in d)

    def test_compute_damage_metrics_duplicate_export_row(self) -> None:
        rj = {
            "question_1_gpt": {
                "normalized_damages": [
                    {
                        "part": "Капот передний",
                        "damage_type": "деформация",
                        "description": "вмятина лкп",
                    },
                    {
                        "part": "Капот передний",
                        "damage_type": "деформация",
                        "description": "вмятина лкп",
                    },
                ],
            },
            "damage_table": {"rows": [{"part_name": "X", "damage_description": "y"}]},
            "question_1_analysis": {
                "normalized_damages": [],
                "merge_drop_trace": [],
            },
        }
        m = compute_damage_metrics(rj)
        dc = m["damage_counts"]
        self.assertEqual(dc["export_source_branch"], "question_1_gpt")
        self.assertEqual(dc["export_candidates_before_filter"], 2)
        self.assertEqual(dc["final_docx_count"], 1)
        reasons = [d["drop_reason"] for d in m["dropped_damage_rows"]]
        self.assertIn("merged_same_part", reasons)

    def test_compute_damage_metrics_matches_table_row_count(self) -> None:
        rj = {
            "damage_table": {
                "rows": [
                    {
                        "part_name": "Дверь передняя правая",
                        "damage_description": "деформация лкп",
                        "source_filename": "act.pdf",
                    },
                    {
                        "part_name": "9008F4",
                        "damage_description": "197 713.00",
                        "source_filename": "act.pdf",
                    },
                ]
            },
            "question_1_analysis": {
                "normalized_damages": [
                    {
                        "part": "дверь передняя правая",
                        "damage_type": "деформация",
                        "descriptions": ["деформация лкп"],
                    }
                ],
                "merge_drop_trace": [],
            },
        }
        rows = build_export_damage_rows(rj)
        m = compute_damage_metrics(rj)
        self.assertEqual(m["damage_counts"]["final_docx_count"], len(rows))

    def test_description_max_length(self) -> None:
        long = "деформация " * 80
        t = normalize_damage_description(long, max_len=170)
        self.assertLessEqual(len(t), 175)

    def test_clean_damage_duplicate_start(self) -> None:
        self.assertEqual(
            clean_damage_description("деформация деформация с изгибом"),
            "деформация с изгибом",
        )
        self.assertEqual(clean_damage_description("разрушение разрушение"), "разрушение")
        self.assertEqual(clean_damage_description("отсутствие отсутствует"), "отсутствует")

    def test_clean_damage_incomplete_tail(self) -> None:
        t = clean_damage_description("вмятина лкп следы некачественного")
        self.assertNotIn("некачественного", t.lower())

    def test_clean_damage_slash_duplicate(self) -> None:
        self.assertEqual(
            clean_damage_description("слом/разрушение слом; остальное"),
            "слом; остальное",
        )

    def test_dedupe_question2_enum(self) -> None:
        s = (
            "В их числе: облицовка заднего бампера, облицовка заднего бампера и капот."
        )
        d = dedupe_question2_enumeration(s)
        self.assertEqual(d.lower().count("облицовка заднего бампера"), 1)

    def test_strip_servicing_words_three_examples(self) -> None:
        self.assertEqual(
            strip_servicing_words_damage_description(
                "повреждения: поврежден капот, имеются сколы"
            ).lower(),
            "капот, сколы",
        )
        self.assertEqual(
            strip_servicing_words_damage_description(
                "повреждения — имеются царапины"
            ).lower(),
            "царапины",
        )
        self.assertEqual(
            strip_servicing_words_damage_description(
                "повреждена дверь, имеются царапины"
            ).lower(),
            "дверь, царапины",
        )

    def test_strip_servicing_only_filler_returns_original(self) -> None:
        only = "имеются"
        self.assertEqual(strip_servicing_words_damage_description(only), only)


if __name__ == "__main__":
    unittest.main()
