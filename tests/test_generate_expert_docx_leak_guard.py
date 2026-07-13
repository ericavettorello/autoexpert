# -*- coding: utf-8 -*-
from __future__ import annotations

import unittest

from docx import Document

from app.services.reporting.generate_expert_docx import (
    DocxTechnicalLeakError,
    assert_docx_text_has_no_technical_leak,
)


class TestDocxLeakGuard(unittest.TestCase):
    def test_clean_document_passes(self) -> None:
        doc = Document()
        doc.add_paragraph("Заключение по материалам дела")
        doc.add_paragraph("Перечень повреждений приведён в таблице.")
        assert_docx_text_has_no_technical_leak(doc)

    def test_leak_raises(self) -> None:
        doc = Document()
        doc.add_paragraph("Краткий итог по повреждениям (внутренний текст)")
        with self.assertRaises(DocxTechnicalLeakError):
            assert_docx_text_has_no_technical_leak(doc)

    def test_leak_result_json(self) -> None:
        doc = Document()
        doc.add_paragraph("См. result_json для деталей")
        with self.assertRaises(DocxTechnicalLeakError):
            assert_docx_text_has_no_technical_leak(doc)


if __name__ == "__main__":
    unittest.main()
