# -*- coding: utf-8 -*-
from __future__ import annotations

import unittest

from app.services.reporting.reanalysis_diff import (
    build_document_set_fingerprint,
    compute_reanalysis_diff_block,
    document_sets_match,
    make_damage_analysis_snapshot,
)


class _FakeDoc:
    def __init__(self, filename: str, file_path: str) -> None:
        self.filename = filename
        self.file_path = file_path


class TestReanalysisDiff(unittest.TestCase):
    def test_no_block_first_run(self) -> None:
        fp = {"signature": "abc", "files": [{"filename": "a.pdf", "size_bytes": 1, "sha256": ""}]}
        rj: dict = {"damage_counts": {"export_source_branch": "damage_table"}, "dropped_damage_rows": []}
        block = compute_reanalysis_diff_block(
            previous_snapshot=None,
            new_fingerprint=fp,
            new_result_json=rj,
            new_export_rows=[{"part_name": "Капот", "damage_description": "вмятина"}],
        )
        self.assertIsNone(block)

    def test_no_block_same_table(self) -> None:
        fp = {"signature": "sig1", "files": [{"filename": "a.pdf", "size_bytes": 10, "sha256": "x"}]}
        prev = {
            "document_set_signature": "sig1",
            "document_files": fp["files"],
            "final_export_rows": [{"part_name": "Капот", "damage_description": "вмятина"}],
        }
        rj: dict = {"damage_counts": {"export_source_branch": "damage_table"}, "dropped_damage_rows": []}
        block = compute_reanalysis_diff_block(
            previous_snapshot=prev,
            new_fingerprint=fp,
            new_result_json=rj,
            new_export_rows=[{"part_name": "Капот", "damage_description": "вмятина"}],
        )
        self.assertIsNone(block)

    def test_block_when_row_removed_and_drop_matches(self) -> None:
        fp = {"signature": "sig1", "files": [{"filename": "a.pdf", "size_bytes": 10, "sha256": "x"}]}
        prev = {
            "document_set_signature": "sig1",
            "document_files": fp["files"],
            "final_export_rows": [
                {"part_name": "Капот передний", "damage_description": "деформация"},
                {"part_name": "Бампер", "damage_description": "царапины"},
            ],
        }
        rj: dict = {
            "damage_counts": {"export_source_branch": "damage_table"},
            "dropped_damage_rows": [
                {
                    "original_part_name": "Бампер",
                    "original_damage_description": "царапины",
                    "drop_reason": "weak_or_noise",
                    "stage": "export_filter",
                }
            ],
            "damage_table": {"rows": []},
            "question_1_analysis": {},
        }
        block = compute_reanalysis_diff_block(
            previous_snapshot=prev,
            new_fingerprint=fp,
            new_result_json=rj,
            new_export_rows=[{"part_name": "Капот передний", "damage_description": "деформация"}],
        )
        self.assertIsNotNone(block)
        assert block is not None
        self.assertTrue(block.get("is_repeat_analysis"))
        self.assertEqual(block.get("previous_rows_count"), 2)
        self.assertEqual(block.get("current_rows_count"), 1)
        removed = block.get("removed_rows") or []
        self.assertEqual(len(removed), 1)
        self.assertEqual(removed[0].get("reason_code"), "quality_filter_removed")

    def test_document_sets_match_jaccard(self) -> None:
        files_old = [
            {"filename": f"f{i}.pdf", "size_bytes": 10, "sha256": f"h{i}"} for i in range(19)
        ]
        files_new = files_old + [{"filename": "extra.pdf", "size_bytes": 1, "sha256": "z"}]
        a = {"document_set_signature": "old", "document_files": files_old}
        new_fp = {"signature": "new", "files": files_new}
        ok, mode = document_sets_match(a, new_fp, min_jaccard=0.95)
        self.assertTrue(ok)
        self.assertEqual(mode, "jaccard_files")

    def test_make_snapshot_shape(self) -> None:
        fp = build_document_set_fingerprint(
            [_FakeDoc("x.txt", __file__)]  # real file for size/hash
        )
        snap = make_damage_analysis_snapshot(
            fingerprint=fp,
            export_rows=[{"part_name": "P", "damage_description": "d"}],
            result_json={
                "damage_counts": {"export_source_branch": "damage_table", "final_docx_count": 1},
                "damage_table": {"rows": []},
            },
            timestamp_iso="2026-01-01T00:00:00+00:00",
        )
        self.assertIn("document_set_signature", snap)
        self.assertEqual(len(snap.get("final_export_rows") or []), 1)


if __name__ == "__main__":
    unittest.main()
