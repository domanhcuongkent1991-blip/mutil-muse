#!/usr/bin/env python3
"""Cot Vi tri luu trang Kho file (03/12/2026)."""
import tempfile
import unittest
from pathlib import Path

from pc.center import center_store as store_mod
from pc.ui import ui_pages


class TestKhoFileViTri(unittest.TestCase):
    def test_list_files_reports_store_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = store_mod.CenterStore(root)
            saved = store.save_file(
                "muse-1996", "bao-cao.txt", b"noi dung")
            rows = store.list_files()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["file_id"], saved["file_id"])
            self.assertTrue(rows[0]["store_is_default"])
            self.assertTrue(
                rows[0]["store_dir"].endswith("center/files"))

    def test_page_renders_location_column(self):
        files = [{
            "file_id": "f-0123456789ab",
            "file_name": "bao-cao.txt",
            "file_size": 10,
            "uploaded_by": "muse-1996",
            "uploaded_at": "2026-12-03T10:00:00+07:00",
            "deleted": False,
            "room": "chung",
            "store_dir": "/data/kho-rieng",
            "store_is_default": False,
        }]
        html = ui_pages.center_files_page_html(
            files, "csrf", {"muse-1996": "1996"},
            current_store_dir="/data/kho-rieng")
        self.assertIn("Vị trí lưu", html)
        # Duong dan chi ngat tai dau gach (sua 22:42 03/12/2026).
        self.assertIn("Tùy chọn — /<wbr>data/<wbr>kho-rieng", html)
        self.assertIn(
            "Thư mục lưu hiện tại: /<wbr>data/<wbr>kho-rieng", html)
        self.assertIn('class="file-sender"', html)
        self.assertIn('class="file-store"', html)
        for column in ("Tên file", "Dung lượng", "Người gửi",
                       "Ngày gửi", "Phòng", "Trạng thái"):
            self.assertIn(column, html)


if __name__ == "__main__":
    unittest.main()
