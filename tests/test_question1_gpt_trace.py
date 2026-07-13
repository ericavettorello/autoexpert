"""Трассировка question_1_gpt: прозрачность 7→5 (анализ vs GPT)."""

from __future__ import annotations

import unittest

from app.services.llm.question1_gpt_analysis import (
    REASON_NOT_IN_GPT_NORMALIZED,
    _build_question_1_gpt_trace,
)


class TestQuestion1GptTrace(unittest.TestCase):
    def test_trace_counts_seven_to_five_style(self) -> None:
        """Пример: в question_1_analysis 7 строк, GPT вернул 5 — 2 не сопоставлены с ответом модели."""
        q1a_nd = [
            {"part": "Деталь A", "damage_type": "дефект 1", "descriptions": []},
            {"part": "Деталь B", "damage_type": "дефект 2", "descriptions": []},
            {"part": "Деталь C", "damage_type": "дефект 3", "descriptions": []},
            {"part": "Деталь D", "damage_type": "дефект 4", "descriptions": []},
            {"part": "Деталь E", "damage_type": "дефект 5", "descriptions": []},
            {"part": "Деталь F", "damage_type": "дефект 6", "descriptions": []},
            {"part": "Деталь G", "damage_type": "дефект 7", "descriptions": []},
        ]
        gpt_five = [
            {"part": "Деталь A", "damage_type": "дефект 1", "description": ""},
            {"part": "Деталь B", "damage_type": "дефект 2", "description": ""},
            {"part": "Деталь C", "damage_type": "дефект 3", "description": ""},
            {"part": "Деталь D", "damage_type": "дефект 4", "description": ""},
            {"part": "Деталь E", "damage_type": "дефект 5", "description": ""},
        ]
        tr = _build_question_1_gpt_trace(
            question_1_analysis={"normalized_damages": q1a_nd},
            damage_table={},
            normalized_after_filter=gpt_five,
            validation_excluded=[],
        )
        self.assertEqual(tr["input_candidates_count"], 7)
        self.assertEqual(tr["output_candidates_count"], 5)
        self.assertEqual(len(tr["excluded_rows"]), 2)
        reasons = {r["reason"] for r in tr["excluded_rows"]}
        self.assertIn(REASON_NOT_IN_GPT_NORMALIZED, reasons)

    def test_validation_excluded_has_explicit_reason(self) -> None:
        tr = _build_question_1_gpt_trace(
            question_1_analysis={"normalized_damages": []},
            damage_table={"rows": [{"part_name": "X"}]},
            normalized_after_filter=[],
            validation_excluded=[
                {
                    "part": "узел",
                    "damage_description": "царапина",
                    "reason": "слишком общее наименование детали (отброшено валидацией)",
                }
            ],
        )
        self.assertEqual(len(tr["excluded_rows"]), 1)
        self.assertIn("валидацией", tr["excluded_rows"][0]["reason"])


if __name__ == "__main__":
    unittest.main()
