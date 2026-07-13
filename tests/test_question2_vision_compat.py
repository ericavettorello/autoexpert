from __future__ import annotations

import unittest

from app.services.llm.question2_damage_matching import _vision_photo_damages_for_prompt


class TestQuestion2VisionCompat(unittest.TestCase):
    def test_new_vision_shape_is_flattened_for_prompt(self) -> None:
        items = [
            {
                "document_id": 1,
                "filename": "a.jpg",
                "findings": [
                    {"part": "дверь левая", "damage_type": "царапина", "confidence": 0.7},
                    {"part": "крыло левое", "damage_type": "вмятина", "confidence": 0.8},
                ],
            }
        ]
        out = _vision_photo_damages_for_prompt(
            items,
            max_items=10,
            part_max=100,
            damage_type_max=100,
        )
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]["part"], "дверь левая")
        self.assertEqual(out[0]["damage_type"], "царапина")


if __name__ == "__main__":
    unittest.main()
