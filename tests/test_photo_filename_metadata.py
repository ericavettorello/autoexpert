# -*- coding: utf-8 -*-
from __future__ import annotations

import unittest

from app.services.parsing.photo_filename_metadata import parse_photo_filename_metadata


class TestPhotoFilenameMetadata(unittest.TestCase):
    def test_img_krylo_lenorm(self) -> None:
        m = parse_photo_filename_metadata("IMG_Крыло-ЛЕВОЕ.jpg")
        self.assertEqual(m["detected_part"], "крыло")
        self.assertEqual(m["side"], "левая")
        self.assertTrue(m["use_for_matching"])

    def test_translit_krylo_left(self) -> None:
        m = parse_photo_filename_metadata("krylo_left_1.jpg")
        self.assertEqual(m["detected_part"], "крыло")
        self.assertEqual(m["side"], "левая")
        self.assertTrue(m["use_for_matching"])

    def test_dsc_weak(self) -> None:
        m = parse_photo_filename_metadata("DSC0001.jpg")
        self.assertFalse(m["use_for_matching"])

    def test_archive_inner_path(self) -> None:
        m = parse_photo_filename_metadata(r"inner\hood_front.jpg")
        self.assertEqual(m["detected_part"], "капот")
        self.assertEqual(m["zone"], "front")


if __name__ == "__main__":
    unittest.main()
