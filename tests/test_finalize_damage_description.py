# -*- coding: utf-8 -*-
"""Тесты финальной нормализации описаний для DOCX (вопрос 1)."""

from __future__ import annotations

import unittest

from app.services.reporting.finalize_damage_description import finalize_damage_description


class TestFinalizeDamageDescription(unittest.TestCase):
    def test_lkp_duplicate_clause(self) -> None:
        inp = (
            "деформация и нарушение лакокрасочного покрытия; "
            "нарушение лакокрасочного покрытия"
        )
        self.assertEqual(finalize_damage_description(inp), "деформация, нарушение ЛКП")

    def test_slom_razrushenie_merge(self) -> None:
        inp = "слом / разрушение слом; разрушение крепежной проушины справа"
        self.assertEqual(
            finalize_damage_description(inp),
            "слом, разрушение крепежной проушины справа",
        )

    def test_deformacija_dedupe_and_fuse(self) -> None:
        inp = (
            "деформация с изгибом; объемная деформация с изгибом в средней части; "
            "деформация с заломом и потертостями"
        )
        self.assertEqual(
            finalize_damage_description(inp),
            "деформация с изгибом, залом, потертости",
        )

    def test_deformacija_lkp_reorder(self) -> None:
        inp = (
            "деформация и нарушение лакокрасочного покрытия "
            "деформация с изгибом в задней части"
        )
        self.assertEqual(
            finalize_damage_description(inp),
            "деформация с изгибом, нарушение ЛКП",
        )

    def test_long_single_clause_truncates_without_recursion(self) -> None:
        """Регрессия: один длинный кусок без «;» не должен вызывать RecursionError в _truncate_by_segments."""
        inp = "деформация с изгибом " + "и потертости " * 80
        out = finalize_damage_description(inp)
        # Лимит итоговой ячейки увеличен для полного перечня повреждений по детали (см. finalize_damage_description).
        self.assertLessEqual(len(out), 2900)
        self.assertIn("деформация", out.lower())

    def test_extreme_length_truncates_below_hard_cap(self) -> None:
        inp = "скол " * 4000
        out = finalize_damage_description(inp)
        self.assertLessEqual(len(out), 2900)

    def test_genitive_then_deformation_reordered(self) -> None:
        inp = "облицовки и навесных элементов деформация (среднее)"
        out = finalize_damage_description(inp, "Бампер")
        self.assertIn("деформация облицовки и навесных элементов", out.lower())

    def test_vague_panel_gets_part_genitive(self) -> None:
        inp = "деформация передней левой части внешней панели (среднее)"
        out = finalize_damage_description(inp, "Бампер передний")
        self.assertIn("панели бампера", out.lower())


if __name__ == "__main__":
    unittest.main()
