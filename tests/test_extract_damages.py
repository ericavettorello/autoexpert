# -*- coding: utf-8 -*-
"""Тесты извлечения повреждений (extract_damages). Запуск: python -m unittest tests.test_extract_damages"""

from __future__ import annotations

import unittest

from app.services.parsing.extract_damages import (
    _clean_damage_description_text,
    extract_all_parts_inline_from_line,
    extract_damages_from_texts,
    is_methodological_damage_text,
    normalize_damage_rows,
)


class TestExtractDamages(unittest.TestCase):
    def test_1_methodology_only_no_rows(self) -> None:
        text = """
        Применяемые термины.
        Вмятины — повреждения, глубина которых более 1 мм без повреждения лакокрасочного покрытия.
        Царапины — следы, ширина которых менее 3 мм.
        Используемая нормативно-техническая литература.
        """
        self.assertTrue(is_methodological_damage_text(text.strip()))
        r = extract_damages_from_texts(
            [{"document_id": 1, "filename": "m.pdf", "text": text}]
        )
        self.assertEqual(r["summary"]["count"], 0)
        self.assertEqual(r["summary"]["extraction_mode"], "none")

    def test_2_semicolon_list_three_parts(self) -> None:
        text = (
            "капот — вмятина; крыло переднее левое — деформация ЛКП; бампер передний — царапины"
        )
        r = extract_damages_from_texts(
            [{"document_id": 1, "filename": "list.pdf", "text": text}]
        )
        self.assertGreaterEqual(r["summary"]["count"], 3, r)
        parts = {row["part_name"] for row in r["rows"]}
        self.assertTrue(parts & {"Капот", "Крыло передн. лев.", "Передний бампер"})

    def test_3_reference_only_act_no_false_rows(self) -> None:
        text = (
            "В заключении указано, что характеристики повреждений указаны в акте осмотра "
            "транспортного средства без перечисления конкретных элементов."
        )
        r = extract_damages_from_texts(
            [{"document_id": 1, "filename": "ref.pdf", "text": text}]
        )
        self.assertEqual(r["summary"]["count"], 0)

    def test_4_mixed_doc_ignores_intro_extracts_damage_block(self) -> None:
        text = """
        Вводная часть.
        На разрешение эксперта поставлены следующие вопросы.
        Методы, применяемые в исследовании.

        По результатам осмотра на транспортном средстве выявлены следующие повреждения:
        капот — вмятина лкп; дверь передняя правая — царапины; фонарь задний правый — трещина.
        """
        r = extract_damages_from_texts(
            [{"document_id": 1, "filename": "mix.pdf", "text": text}]
        )
        self.assertGreaterEqual(r["summary"]["count"], 2, r)
        modes = {"table", "fallback_text", "narrative_text"}
        self.assertIn(r["summary"]["extraction_mode"], modes)

    def test_5_realistic_expert_excerpt_at_least_one_row(self) -> None:
        # Фрагмент в духе экспертного PDF (ТТИ/заключение): шапка + табличный фрагмент + текст
        text = """
        ООО «Техническая экспертиза»
        Исследование по вопросу №1

        Таблица №1. Описание повреждений по результатам осмотра
        № наименование описание повреждений
        1 Капот вмятины лкп деформация
        2 Бампер передний царапины сколы
        3 Крыло переднее левое деформация геометрии

        По вопросу №2 определена стоимость восстановительного ремонта.
        """
        r = extract_damages_from_texts(
            [{"document_id": 1, "filename": "У-26-10029_3020-008_Козлов Т.А._ТТИ.pdf", "text": text}]
        )
        self.assertGreaterEqual(
            r["summary"]["count"],
            1,
            (r["summary"], r.get("warnings")),
        )

    def test_6_clean_description_truncates_analysis(self) -> None:
        raw = (
            "вмятина лкп; вмятина лкп; деформация. Пришли к выводу, что повреждения согласуются с ДТП"
        )
        cleaned = _clean_damage_description_text(raw)
        self.assertNotIn("выводу", cleaned.lower())
        self.assertIn("вмятина", cleaned.lower())

    def test_7_normalize_splits_multi_part_description(self) -> None:
        rows = [
            {
                "part_name": "Капот",
                "damage_description": "капот — вмятина; бампер передний — скол лкп",
                "expert_comment": "-",
                "source_filename": "x.pdf",
            }
        ]
        out = normalize_damage_rows(rows)
        parts = {r["part_name"] for r in out}
        self.assertIn("Капот", parts)
        self.assertTrue(any("бампер" in p.lower() for p in parts), parts)

    def test_8_extract_all_parts_inline_two_in_one_line(self) -> None:
        line = "капот вмятина лкп, крыло переднее левое деформация"
        pairs = extract_all_parts_inline_from_line(line)
        self.assertGreaterEqual(len(pairs), 2, pairs)


if __name__ == "__main__":
    unittest.main()
