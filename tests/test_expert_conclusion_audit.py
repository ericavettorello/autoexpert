# -*- coding: utf-8 -*-
"""Тесты внутреннего аудита экспертного заключения (блоки 1–2)."""

from __future__ import annotations

import unittest

from app.services.reporting.expert_conclusion_audit import (
    run_audit_loop,
    strip_banned_empty_phrases,
)


class TestExpertConclusionAudit(unittest.TestCase):
    def test_audit_empty_payload_passes(self) -> None:
        rj: dict = {}
        rb1, eb2, fixes, ok = run_audit_loop(rj, [], [], lambda _row, _rj: [])
        self.assertEqual(rb1, [])
        self.assertEqual(eb2, [])
        self.assertIsInstance(fixes, list)
        self.assertTrue(ok)

    def test_strip_banned_phrase(self) -> None:
        t = strip_banned_empty_phrases("указан в перечне деформация; скол")
        self.assertNotIn("перечне", t.lower())


if __name__ == "__main__":
    unittest.main()
