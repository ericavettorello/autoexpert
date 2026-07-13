# -*- coding: utf-8 -*-
"""Экспертный формат ячейки «Описание повреждений» для DOCX."""

from __future__ import annotations

import unittest

from app.services.reporting.expert_format_damage_cell import (
    expert_format_damage_cell,
    normalize_damage_phrase,
)


class TestExpertFormatDamageCell(unittest.TestCase):
    def test_fallback_only_without_concrete_type(self) -> None:
        self.assertEqual(expert_format_damage_cell("капот"), "повреждение капота")
        self.assertEqual(expert_format_damage_cell("бампер"), "повреждение бампера")
        self.assertEqual(
            expert_format_damage_cell(
                "в описании также указаны элементы крепления крыла"
            ),
            "повреждение креплений крыла",
        )

    def test_never_replaces_concrete_type_with_generic(self) -> None:
        self.assertEqual(
            expert_format_damage_cell("вмятина капота"),
            "вмятина капота",
        )
        self.assertEqual(
            expert_format_damage_cell("деформация переднего крыла"),
            "деформация переднего крыла",
        )
        self.assertEqual(
            expert_format_damage_cell("сколы ЛКП бампера"),
            "сколы ЛКП бампера",
        )
        self.assertEqual(
            expert_format_damage_cell("сколы на бампере"),
            "сколы на бампере",
        )
        self.assertEqual(
            expert_format_damage_cell("трещина стекла"),
            "трещина стекла",
        )

    def test_strips_narrative_keeps_fallback_when_no_type(self) -> None:
        self.assertEqual(
            expert_format_damage_cell(
                "в описании указано, что капот имеет повреждения"
            ),
            "повреждение капота",
        )

    def test_part_name_fallback_when_description_empty(self) -> None:
        self.assertEqual(
            expert_format_damage_cell("—", part_name="Капот"),
            "повреждение капота",
        )

    def test_consolidates_repeated_generic_damage_with_colon(self) -> None:
        inp = (
            "повреждение клипсажная плита эмблемы, "
            "повреждение накладка ручки, "
            "повреждение крепление крыла"
        )
        exp = (
            "повреждение: клипсажная плита эмблемы, "
            "накладка ручки, крепление крыла"
        )
        self.assertEqual(expert_format_damage_cell(inp), exp)

    def test_does_not_merge_mixed_damage_types(self) -> None:
        inp = "вмятина капота, повреждение бампера"
        self.assertEqual(expert_format_damage_cell(inp), inp)

    def test_consolidates_semicolon_clauses_independently(self) -> None:
        inp = "повреждение плита эмблемы, повреждение накладка ручки; вмятина капота"
        exp = "повреждение: плита эмблемы, накладка ручки; вмятина капота"
        self.assertEqual(expert_format_damage_cell(inp), exp)

    def test_normalize_strips_participle_with_generic(self) -> None:
        self.assertEqual(
            normalize_damage_phrase("повреждение, повреждён капот, вмятина"),
            "повреждение: капот — вмятина",
        )
        self.assertEqual(
            normalize_damage_phrase("повреждение, повреждена деталь"),
            "повреждение: деталь",
        )
        self.assertEqual(
            normalize_damage_phrase("повреждение повреждён"),
            "повреждение",
        )
        self.assertEqual(
            normalize_damage_phrase("повреждение, поврежден капот, вмятина"),
            "повреждение: капот — вмятина",
        )

    def test_normalize_upgrades_colon_tail_detail_and_type(self) -> None:
        self.assertEqual(
            normalize_damage_phrase("повреждение: капот, вмятина"),
            "повреждение: капот — вмятина",
        )


if __name__ == "__main__":
    unittest.main()
