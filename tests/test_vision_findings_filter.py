# -*- coding: utf-8 -*-
"""Пост-фильтрация Vision findings (достоверность)."""

from __future__ import annotations

import unittest

from app.services.llm.vision_damage_analysis import _filter_vision_findings


class TestVisionFindingsFilter(unittest.TestCase):
    def test_keeps_strong_explicit_finding(self) -> None:
        raw = [
            {
                "part": "передний бампер",
                "vehicle_side": "передняя",
                "damage_type": "царапина",
                "severity": "minor",
                "confidence": 0.82,
                "comment": "видны продольные царапины на пластике",
                "requires_human_review": False,
            }
        ]
        out = _filter_vision_findings(raw)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["part"], "передний бампер")

    def test_drops_low_confidence(self) -> None:
        raw = [
            {
                "part": "капот",
                "vehicle_side": "передняя",
                "damage_type": "вмятина",
                "severity": "moderate",
                "confidence": 0.45,
                "comment": "заметная вмятина по центру",
                "requires_human_review": False,
            }
        ]
        self.assertEqual(_filter_vision_findings(raw), [])

    def test_drops_neopredelenо_type(self) -> None:
        raw = [
            {
                "part": "дверь передняя левая",
                "vehicle_side": "левая",
                "damage_type": "неопределено",
                "severity": "undetermined",
                "confidence": 0.9,
                "comment": "что-то странное на двери",
                "requires_human_review": False,
            }
        ]
        self.assertEqual(_filter_vision_findings(raw), [])

    def test_drops_requires_human_review(self) -> None:
        raw = [
            {
                "part": "крыло переднее правое",
                "vehicle_side": "правая",
                "damage_type": "скол",
                "severity": "minor",
                "confidence": 0.95,
                "comment": "скол лкп у кромки",
                "requires_human_review": True,
            }
        ]
        self.assertEqual(_filter_vision_findings(raw), [])

    def test_drops_generic_part(self) -> None:
        raw = [
            {
                "part": "кузов",
                "vehicle_side": "неопределено",
                "damage_type": "царапина",
                "severity": "minor",
                "confidence": 0.88,
                "comment": "царапины на кузовных панелях",
                "requires_human_review": False,
            }
        ]
        self.assertEqual(_filter_vision_findings(raw), [])

    def test_drops_speculation(self) -> None:
        raw = [
            {
                "part": "задняя дверь правая",
                "vehicle_side": "правая",
                "damage_type": "вмятина",
                "severity": "moderate",
                "confidence": 0.91,
                "comment": "возможно вмятина, плохо видно",
                "requires_human_review": False,
            }
        ]
        self.assertEqual(_filter_vision_findings(raw), [])

    def test_drops_without_damage_tokens(self) -> None:
        raw = [
            {
                "part": "передний бампер",
                "vehicle_side": "передняя",
                "damage_type": "minor",
                "severity": "minor",
                "confidence": 0.9,
                "comment": "участок выглядит иначе чем остальное",
                "requires_human_review": False,
            }
        ]
        self.assertEqual(_filter_vision_findings(raw), [])

    def test_example_raw_five_kept_zero(self) -> None:
        """Документация поведения: пять слабых находок → ноль после фильтра — норма."""
        raw = [
            {
                "part": "кузов",
                "vehicle_side": "неопределено",
                "damage_type": "неопределено",
                "severity": "undetermined",
                "confidence": 0.55,
                "comment": "ок",
                "requires_human_review": True,
            },
            {
                "part": "автомобиль",
                "vehicle_side": "передняя",
                "damage_type": "царапина",
                "severity": "minor",
                "confidence": 0.5,
                "comment": "вероятно царапина на капоте",
                "requires_human_review": False,
            },
        ] * 2 + [
            {
                "part": "часть",
                "vehicle_side": "левая",
                "damage_type": "вмятина",
                "severity": "moderate",
                "confidence": 0.7,
                "comment": "хм",
                "requires_human_review": False,
            },
        ]
        out = _filter_vision_findings(raw)
        self.assertEqual(len(raw), 5)
        self.assertEqual(len(out), 0)


if __name__ == "__main__":
    unittest.main()
