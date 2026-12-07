#!/usr/bin/env python3
"""Test bo khoi ghi chu duoi o nhap Chat (ban 1.1.1, 04/12/2026).

Chi dao chu nhan: bo han 4 dong ghi chu duoi o nhap tin nhan
de vung tin nhan rong hon, o tat ca cac phong (phong chung va
phong rieng). Giu o nhap, "Gui cho:", dinh kem file, nut Gui.

unittest, stdlib-only.
"""

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from pc.ui import ui_pages  # noqa: E402

NOTES = (
    "Enter gửi · Shift+Enter xuống dòng.",
    "Chỉ gửi tin hỏi (hoi).",
    "Đừng tải lên file chứa mật khẩu/mã bí mật.",
    "Đổi phòng sẽ mất file đã chọn",
)


class TestBoGhiChuChat(unittest.TestCase):
    def _form(self, room):
        return ui_pages.center_chat_form_html(
            "csrf-test", room=room,
            recipients=[("muse-1996", "muse@1996")])

    def test_notes_removed_in_common_room(self):
        form = self._form("chung")
        for note in NOTES:
            self.assertNotIn(note, form)

    def test_notes_removed_in_private_room(self):
        form = self._form("dm:muse-1996")
        for note in NOTES:
            self.assertNotIn(note, form)

    def test_form_core_kept(self):
        for room in ("chung", "dm:muse-1996"):
            form = self._form(room)
            self.assertIn('id="center-hoi-body"', form)
            self.assertIn("Gửi cho:", form)
            self.assertIn('id="center-hoi-file"', form)
            self.assertIn(">Gửi</button>", form)
            self.assertIn("Bấm chọn từng tài khoản", form)

    def test_version_111(self):
        self.assertEqual(ui_pages.APP_VERSION, "1.4.0")


if __name__ == "__main__":
    unittest.main()
