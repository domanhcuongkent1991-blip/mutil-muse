#!/usr/bin/env python3
"""Test ten chinh thuc + phien ban Mutil Agent (04/12/2026).

Chu nhan duyet: ten hien thi "Mutil Agent" o thanh tren, trang
dang nhap va tieu de trinh duyet; phien ban 1.0.0 o cuoi trang
Cai dat; nhat ky phien ban tai pc/ui/CHANGELOG.md.

Chay bang:
  python3 -m unittest tests.unit.test_center_ui_mutil_agent_04_12 -v
Chuan: unittest, stdlib-only, khong socket, khong secret that.
"""

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from pc.ui import ui_pages  # noqa: E402
from pc.ui.ui_static import APP_CSS  # noqa: E402

CHANGELOG = (Path(__file__).resolve().parents[2]
             / "pc" / "ui" / "CHANGELOG.md")


class TestTenVaPhienBan(unittest.TestCase):
    def test_hang_ten_va_phien_ban(self):
        self.assertEqual(ui_pages.APP_NAME, "Mutil Agent")
        self.assertEqual(ui_pages.APP_VERSION, "1.5.0")

    def test_tieu_de_trinh_duyet_co_ten_app(self):
        html = ui_pages.layout("Test", "<p>x</p>", csrf_token="tok")
        self.assertIn("<title>Test — Mutil Agent</title>", html)
        # Tieu de da chua ten app thi khong lap hai lan.
        html2 = ui_pages.layout("Mutil Agent", "<p>x</p>",
                                csrf_token="tok")
        self.assertIn("<title>Mutil Agent</title>", html2)
        self.assertNotIn("Mutil Agent — Mutil Agent", html2)

    def test_thanh_tren_co_ten_app(self):
        html = ui_pages.layout("Test", "<p>x</p>", csrf_token="tok")
        self.assertIn(
            '<span class="topbar-brand">Mutil Agent '
            '<span class="topbar-version">· 1.5.0</span></span>', html)
        self.assertIn('<span class="topbar-title">Test</span>', html)
        # Ten app dung truoc tieu de trang tren thanh tren.
        self.assertLess(html.index("topbar-brand"),
                        html.index("topbar-title"))

    def test_trang_dang_nhap_co_ten_app(self):
        html = ui_pages.login_page_html(login_csrf="tok")
        self.assertIn('<p class="login-brand">Mutil Agent</p>', html)
        self.assertIn("<title>Đăng nhập — Mutil Agent</title>", html)
        self.assertIn('<form method="post" action="/login">', html)
        self.assertIn('name="login_csrf"', html)

    def test_cuoi_trang_cai_dat_co_phien_ban(self):
        html = ui_pages.ui_settings_page_html({}, "tok")
        self.assertIn(
            '<p class="app-version">Mutil Agent · Phiên bản 1.5.0</p>',
            html)
        # Dong phien ban nam sau nhom cuoi (Link chung).
        self.assertLess(html.index('id="nhom-link-chung"'),
                        html.index("app-version"))

    def test_css_co_quy_tac_ten_va_phien_ban(self):
        self.assertIn(".topbar-brand", APP_CSS)
        self.assertIn(".topbar-version", APP_CSS)
        # Man hep (dien thoai ~390px): thu nho chu thay vi cat.
        self.assertIn("@media (max-width: 480px)", APP_CSS)
        self.assertIn(".login-brand", APP_CSS)
        self.assertIn(".app-version", APP_CSS)

    def test_khong_them_style_inline(self):
        for html in (
                ui_pages.layout("Test", "<p>x</p>", csrf_token="tok"),
                ui_pages.login_page_html(login_csrf="tok"),
                ui_pages.ui_settings_page_html({}, "tok")):
            self.assertNotIn('style="', html)


class TestNhatKyPhienBan(unittest.TestCase):
    def test_changelog_co_moc_1_0_0_va_quy_tac(self):
        text = CHANGELOG.read_text(encoding="utf-8")
        self.assertIn("# Nhật ký phiên bản Mutil Agent", text)
        self.assertIn("## 1.0.0 — 04/12/2026", text)
        self.assertIn("## 1.1.1 — 04/12/2026", text)
        self.assertIn("## 1.1.0 — 04/12/2026", text)
        self.assertIn("800107e2", text)
        self.assertIn("thay đổi lớn", text)
        self.assertIn("thêm tính năng", text)
        self.assertIn("sửa lỗi", text)
        self.assertIn("84bd7965", text)


if __name__ == "__main__":
    unittest.main()
