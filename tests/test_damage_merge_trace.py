# -*- coding: utf-8 -*-
"""Слияние повреждений в Q1: только точные дубли + трассировка."""

from __future__ import annotations

import unittest

from app.services.parsing.analyze_damage_sources import (
    merge_similar_damages,
    normalize_damage_entry,
)


class TestDamageMergeTrace(unittest.TestCase):
    def test_same_part_different_description_not_merged(self) -> None:
        n1 = normalize_damage_entry(
            {
                "part_name": "Правое переднее крыло",
                "damage_description": "деформация с вмятиной",
                "source_filename": "a.pdf",
            }
        )
        n2 = normalize_damage_entry(
            {
                "part_name": "Правое переднее крыло",
                "damage_description": "трещина пластика",
                "source_filename": "b.pdf",
            }
        )
        merged, drops = merge_similar_damages([n1, n2])
        self.assertEqual(len(merged), 2)
        self.assertEqual(drops, [])

    def test_exact_duplicate_merged_with_trace(self) -> None:
        n1 = normalize_damage_entry(
            {
                "part_name": "Капот",
                "damage_description": "вмятина, деформация лкп",
                "source_filename": "doc1.pdf",
            }
        )
        n2 = normalize_damage_entry(
            {
                "part_name": "Капот",
                "damage_description": "вмятина, деформация лкп",
                "source_filename": "doc2.pdf",
            }
        )
        merged, drops = merge_similar_damages([n1, n2])
        self.assertEqual(len(merged), 1)
        self.assertEqual(len(drops), 1)
        self.assertEqual(drops[0].get("drop_reason"), "merged_into_other")
        self.assertEqual(drops[0].get("merged_into_row_no"), 1)
        self.assertEqual(drops[0].get("stage"), "question_1_merge")


if __name__ == "__main__":
    unittest.main()
