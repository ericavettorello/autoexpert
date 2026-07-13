# -*- coding: utf-8 -*-
"""Объединение общих и уточнённых названий деталей (бампер / передний правый бампер)."""

from __future__ import annotations

import unittest

from app.services.parsing.analyze_damage_sources import (
    build_headlight_assembly_map,
    collapse_gpt_normalized_damages,
    consolidate_part_labels,
)


class TestPartLabelUnify(unittest.TestCase):
    def test_consolidate_generic_and_specific_bumper(self) -> None:
        m = consolidate_part_labels(["бампер", "передний правый бампер"])
        self.assertEqual(m["передний правый бампер"], "передний правый бампер")
        self.assertEqual(m["бампер"], "передний правый бампер")

    def test_no_merge_when_two_sides(self) -> None:
        m = consolidate_part_labels(["бампер", "левый бампер", "правый бампер"])
        self.assertEqual(m["бампер"], "бампер")

    def test_collapse_gpt_merges_duplicate_parts(self) -> None:
        items = [
            {"part": "бампер", "damage_type": "деформация", "description": "а"},
            {"part": "передний правый бампер", "damage_type": "деформация", "description": "б"},
        ]
        out = collapse_gpt_normalized_damages(items)
        self.assertEqual(len(out), 1)
        self.assertIn("бампер", out[0]["part"].lower())

    def test_headlight_satellites_merge_to_anchor(self) -> None:
        labels = [
            "пластиковая панель в зоне крепления фары",
            "кромка корпуса фары",
            "пластиковый элемент рядом с фарой",
            "правая фара",
        ]
        m = build_headlight_assembly_map(labels)
        self.assertEqual(m["правая фара"], "правая фара")
        self.assertEqual(m["кромка корпуса фары"], "правая фара")
        self.assertEqual(m["пластиковая панель в зоне крепления фары"], "правая фара")
        self.assertEqual(m["пластиковый элемент рядом с фарой"], "правая фара")

    def test_collapse_gpt_merges_headlight_block(self) -> None:
        items = [
            {"part": "кромка корпуса фары", "damage_type": "а", "description": "1"},
            {"part": "правая фара", "damage_type": "б", "description": "2"},
        ]
        out = collapse_gpt_normalized_damages(items)
        self.assertEqual(len(out), 1)
        self.assertIn("правая фара", out[0]["part"].lower())


if __name__ == "__main__":
    unittest.main()
