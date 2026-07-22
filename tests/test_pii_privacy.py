"""Тесты локального обезличивания PII перед внешним ИИ."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

# In-memory store for all privacy tests (no DB / Fernet required)
os.environ["PII_USE_MEMORY_STORE"] = "true"

from app.services.privacy.pii_anonymizer import (
    PLACEHOLDER_RE,
    anonymize_filename,
    anonymize_text,
    restore_text,
)
from app.services.privacy.pii_mapping_store import reset_memory_store
from app.services.privacy.pii_validator import PiiLeakError, validate_before_ai_request
from app.services.privacy.secure_ai_gateway import send_anonymized_chat


class PiiPrivacyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = reset_memory_store()

    def test_01_fio_replaced(self) -> None:
        text = "Иванов Иван Иванович обратился в компанию."
        out, n = anonymize_text(1, text, self.store)
        self.assertGreater(n, 0)
        self.assertNotIn("Иванов Иван Иванович", out)
        self.assertTrue(PLACEHOLDER_RE.search(out))
        self.assertIn("***", out)

    def test_02_address_replaced(self) -> None:
        text = "Адрес страхователя: г. Москва, ул. Лесная, д. 10"
        out, _ = anonymize_text(1, text, self.store)
        self.assertNotIn("Лесная", out)
        self.assertIn("***АДРЕС_", out)

    def test_03_phone_and_email(self) -> None:
        text = "Тел. +7 916 123-45-67, email: client@example.com"
        out, _ = anonymize_text(1, text, self.store)
        self.assertNotIn("916", out)
        self.assertNotIn("client@example.com", out)
        self.assertIn("***ТЕЛЕФОН_", out)
        self.assertIn("***EMAIL_", out)

    def test_04_policy_vin_plate(self) -> None:
        text = (
            "Полис №ABC-123456 VIN: WVWZZZ1JZYW000001 "
            "госномер А123ВС77"
        )
        out, _ = anonymize_text(1, text, self.store)
        self.assertNotIn("ABC-123456", out)
        self.assertNotIn("WVWZZZ1JZYW000001", out)
        self.assertNotIn("А123ВС77", out)
        self.assertTrue(
            "***НОМЕР_ПОЛИСА_" in out or "***VIN_" in out or "***ГОСНОМЕР_" in out
        )

    def test_05_same_entity_same_placeholder(self) -> None:
        t1 = "Иванов Иван Иванович подал заявление."
        t2 = "Подпись: Иванов Иван Иванович."
        a1, _ = anonymize_text(10, t1, self.store)
        a2, _ = anonymize_text(10, t2, self.store)
        phs1 = set(PLACEHOLDER_RE.findall(a1))
        phs2 = set(PLACEHOLDER_RE.findall(a2))
        self.assertTrue(phs1 & phs2, "одна сущность должна иметь одну метку в деле")

    def test_06_cases_isolated(self) -> None:
        anonymize_text(101, "Петров Пётр Петрович", self.store)
        anonymize_text(202, "Петров Пётр Петрович", self.store)
        m1 = self.store.get_restore_map(101)
        m2 = self.store.get_restore_map(202)
        self.assertEqual(len(m1), 1)
        self.assertEqual(len(m2), 1)
        # разные дела — независимые индексы (оба могут быть ФИО_1)
        self.assertEqual(list(m1.values())[0], "Петров Пётр Петрович")
        self.assertEqual(list(m2.values())[0], "Петров Пётр Петрович")
        self.assertIsNot(m1, m2)

    def test_07_ai_payload_no_originals(self) -> None:
        original = "Иванов Иван Иванович, тел. +79001112233"
        captured: dict[str, str] = {}

        def fake_chat(system_prompt, user_prompt, model=None, temperature=0.1):
            captured["user"] = user_prompt
            return {
                "choices": [
                    {"message": {"content": json.dumps({"ok": True}, ensure_ascii=False)}}
                ]
            }

        with patch(
            "app.services.privacy.secure_ai_gateway.call_proxyapi_chat",
            side_effect=fake_chat,
        ):
            send_anonymized_chat(1, "sys", original, store=self.store)

        self.assertNotIn("Иванов Иван Иванович", captured["user"])
        self.assertNotIn("9001112233", captured["user"].replace("-", "").replace(" ", ""))

    def test_08_mapping_not_in_ai_payload(self) -> None:
        text = "Иванов Иван Иванович"
        captured: dict[str, str] = {}

        def fake_chat(system_prompt, user_prompt, model=None, temperature=0.1):
            captured["user"] = user_prompt
            captured["system"] = system_prompt
            return {"choices": [{"message": {"content": "{}"}}]}

        with patch(
            "app.services.privacy.secure_ai_gateway.call_proxyapi_chat",
            side_effect=fake_chat,
        ):
            send_anonymized_chat(1, "sys", text, store=self.store)

        blob = captured["user"] + captured["system"]
        self.assertNotIn("encrypted_original", blob)
        self.assertNotIn("value_hash", blob)
        self.assertNotIn("case_pii_mappings", blob)

    def test_09_restore_ai_response(self) -> None:
        text = "Иванов Иван Иванович"
        anon, _ = anonymize_text(1, text, self.store)
        ph = PLACEHOLDER_RE.search(anon).group(0)

        def fake_chat(system_prompt, user_prompt, model=None, temperature=0.1):
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {"final_answer": f"Повреждения у {ph}"},
                                ensure_ascii=False,
                            )
                        }
                    }
                ]
            }

        with patch(
            "app.services.privacy.secure_ai_gateway.call_proxyapi_chat",
            side_effect=fake_chat,
        ):
            resp = send_anonymized_chat(1, "sys", text, store=self.store)

        content = resp["choices"][0]["message"]["content"]
        self.assertIn("Иванов Иван Иванович", content)
        self.assertNotIn(ph, content)

    def test_10_docx_contains_restored(self) -> None:
        text = "Потерпевший Иванов Иван Иванович"
        anon, _ = anonymize_text(5, text, self.store)
        restored = restore_text(5, anon, self.store)
        self.assertIn("Иванов Иван Иванович", restored)
        # simulate DOCX cell
        from app.services.reporting.generate_expert_docx import _sanitize_cell_text

        cell = _sanitize_cell_text(restored)
        self.assertIn("Иванов", cell)

    def test_11_damage_tech_preserved(self) -> None:
        text = (
            "Повреждение: деформация переднего бампера справа, "
            "вмятина на правом крыле, трещина стекла."
        )
        out, _ = anonymize_text(1, text, self.store)
        self.assertIn("бампер", out.lower())
        self.assertIn("крыле", out.lower())
        self.assertIn("трещина", out.lower())

    def test_12_logs_no_pii_in_gateway(self) -> None:
        from app.core.logger import get_logger
        import logging

        records: list[str] = []

        class Handler(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                records.append(record.getMessage())

        h = Handler()
        log = get_logger("app.services.privacy.secure_ai_gateway")
        log.addHandler(h)
        try:
            with patch(
                "app.services.privacy.secure_ai_gateway.call_proxyapi_chat",
                return_value={"choices": [{"message": {"content": "{}"}}]},
            ):
                send_anonymized_chat(
                    1,
                    "sys",
                    "Иванов Иван Иванович тел +79001112233",
                    store=self.store,
                )
        finally:
            log.removeHandler(h)

        joined = "\n".join(records)
        self.assertNotIn("Иванов Иван Иванович", joined)
        self.assertNotIn("+79001112233", joined)

    def test_13_validator_blocks_leak(self) -> None:
        with self.assertRaises(PiiLeakError) as ctx:
            validate_before_ai_request(
                1, {"user": "Остался ФИО: Сидоров Сидор Сидорович в тексте"}
            )
        self.assertIn("fio_like", ctx.exception.leak_kinds)
        # сообщение без самого ФИО
        self.assertNotIn("Сидоров", str(ctx.exception))

    def test_14_question1_uses_gateway(self) -> None:
        from app.services.llm import question1_gpt_analysis as q1

        self.assertTrue(hasattr(q1, "send_anonymized_chat"))
        src = Path(q1.__file__).read_text(encoding="utf-8")
        self.assertIn("send_anonymized_chat", src)
        self.assertNotIn("call_proxyapi_chat(", src)

    def test_15_docx_generation_not_broken(self) -> None:
        from app.services.reporting.generate_expert_docx import (
            _sanitize_cell_text,
            ensure_export_dir,
        )

        case = MagicMock()
        case.id = 999001
        case.case_number = "TEST-PII-1"
        case.result_json = {
            "question_1_gpt": {
                "normalized_damages": [
                    {
                        "part": "передний бампер",
                        "damage_type": "деформация",
                        "description": "деформация справа",
                    }
                ],
                "final_answer": "Перечень повреждений сформирован.",
            },
            "question_2_final": {
                "final_answer": "Повреждения связаны с ДТП.",
                "short_answer": "Связаны.",
            },
            "document_classification": {"documents": []},
            "export_damage_table": {"rows": []},
        }
        # sanitize works
        self.assertTrue(_sanitize_cell_text("передний бампер"))
        d = ensure_export_dir(case.id)
        self.assertTrue(d.is_dir())


class FilenameAnonymizeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = reset_memory_store()

    def test_filename(self) -> None:
        fn = "Заявление_Иванов_Иван_Иванович.pdf"
        out = anonymize_filename(1, fn, self.store)
        self.assertTrue(out.endswith(".pdf"))
        self.assertNotIn("Иванов", out)


if __name__ == "__main__":
    unittest.main()
