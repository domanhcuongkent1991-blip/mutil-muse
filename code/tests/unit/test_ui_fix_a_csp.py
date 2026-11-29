#!/usr/bin/env python3
"""Test P0 CSP doi SỬA LỖI UI (vong va sau audit PC 08:11 ngay 21/11/2026):
bo thuoc tinh style inline khoi HTML server render (CSP
``style-src 'self'`` chan style inline), them nut "Tai lai" canh chip
du lieu cu, bo brand span khoi topbar.

Chon cach sua cham mau: (b) thuoc tinh ``data-color`` + JS ve mau qua
CSSOM (``paintColorDots`` trong APP_JS).
- (a) class theo bang mau co dinh LOAI: mau dat tay la hex #rrggbb
  bat ky (``ui_store.read_accounts`` giu nguyen, chi ve mac dinh khi
  khong hop le) nen khong the bieu dien bang lop class huu han.
- (c) SVG <circle fill="..."> LOAI: trinh duyet xu ly thuoc tinh
  trinh bay SVG khong nhat quan duoi style-src, khong chung minh
  duoc an toan; (b) thi chac chan an toan vi MDN ghi ro gan qua
  ``el.style.*`` bang JS KHONG bi style-src-attr chan.
- Chip stale giu nguyen gan CSSOM ``stale.style.display`` trong
  refreshOne (da chay duoc duoi CSP) + trang thai an ban dau chuyen
  sang class ``.is-hidden`` — it thay doi JS nhat, khong doi hanh vi.

Chay bang: python3 -m unittest tests.unit.test_ui_fix_a_csp -v
Chuan: unittest, stdlib-only, khong socket, khong secret that.
"""

import re
import unittest

from pc.ui import ui_pages
from pc.ui.ui_app import CSP
from pc.ui.ui_static import APP_CSS, APP_JS


class TestStaleWarningHiddenByClass(unittest.TestCase):
    def test_stale_warning_co_class_an_khong_con_style(self):
        html = ui_pages.layout("Test", "<p>x</p>", csrf_token="tok")
        m = re.search(r'<span[^>]*id="stale-warning"[^>]*>', html)
        self.assertIsNotNone(m, "khong render #stale-warning")
        tag = m.group(0)
        self.assertNotIn('style="', tag,
                         "#stale-warning van con thuoc tinh style inline")
        self.assertIn("is-hidden", tag,
                      "#stale-warning phai co class an ban dau")
        m_css = re.search(r"\.is-hidden\s*\{([^}]*)\}", APP_CSS)
        self.assertIsNotNone(m_css, "thieu rule .is-hidden trong APP_CSS")
        self.assertIn("display: none", m_css.group(1),
                      ".is-hidden phai an phan tu (display: none)")

    def test_khong_con_style_inline_trong_toan_bo_topbar(self):
        html = ui_pages.layout("Test", "<p>x</p>", csrf_token="tok")
        topbar = html.split("</div>", 1)[0]
        self.assertNotIn('style="', topbar,
                         "topbar van con thuoc tinh style inline")


class TestColorDotDataColor(unittest.TestCase):
    def _bubble(self, sender, colors):
        return ui_pages.center_message_bubble_html(
            {"kind": "hoi", "from_account": sender, "body": "xin chao",
             "created_at": "2026-11-20T10:00:00+07:00", "seq": 1},
            {"muse-chinh": "Muse chính", "owner": "Chủ nhân"},
            None, colors)

    def test_cham_mau_khong_con_style_co_data_color_dung_mau(self):
        html = self._bubble("muse-chinh", {"muse-chinh": "#7c3aed"})
        self.assertNotIn('style="background:', html,
                         "cham mau van con style=\"background:...\"")
        self.assertIn('data-color="#7c3aed"', html,
                      "cham mau muse-chinh phai mang data-color #7c3aed")
        html_owner = self._bubble("owner", {})
        self.assertIn('data-color="#57534e"', html_owner,
                      "cham mau chu nhan phai mang data-color #57534e")

    def test_mau_dat_tay_bat_ky_van_giu_nguyen(self):
        # Mau dat tay #123abc khong nam trong bang mau co dinh van
        # phai hien dung mau — day la ly do loai phuong an (a).
        html = self._bubble("muse-chinh", {"muse-chinh": "#123abc"})
        self.assertIn('data-color="#123abc"', html,
                      "mau dat tay bat ky phai giu nguyen qua data-color")

    def test_js_ve_mau_qua_cssom_o_du_4_diem_goi(self):
        # paintColorDots: gan dot.style.background tu data-color.
        self.assertIn("paintColorDots", APP_JS)
        self.assertIn('dot.style.background = dot.getAttribute("data-color")',
                      APP_JS)
        self.assertIn("paintColorDots(document)", APP_JS,
                      "thieu goi ve mau luc DOMContentLoaded (render tinh)")
        self.assertIn("paintColorDots(el)", APP_JS,
                      "thieu goi ve mau sau refreshOne thay fragment")
        # (DOI 21/11/2026, nhom B + D5 — NS-02) So diem goi
        # paintColorDots(box) tang 2 -> 3: nhanh pollTick moi cho
        # phong RONG (newestSeq = null) cung chen bong bóng nen cung
        # phai ve lai cham mau; 3 diem = loadOlder + pollTick delta +
        # pollTick phong rong. Ten test giu nguyen ("4 diem goi" dem
        # ca DOMContentLoaded + refreshOne).
        self.assertEqual(APP_JS.count("paintColorDots(box)"), 3,
                         "phai goi ve mau ca sau loadOlder, pollTick "
                         "delta va pollTick phong rong")


class TestMarginTopClass(unittest.TestCase):
    def test_login_va_form_bot_dung_class_mt16(self):
        login = ui_pages.login_page_html()
        self.assertIn('class="mt-16"', login,
                      "trang dang nhap phai dung class mt-16")
        self.assertNotIn('style="margin-top:16px"', login)
        form = ui_pages.bot_form_html("edit", {}, [], "tok",
                                      bot_id="bot-test")
        self.assertIn('class="mt-16"', form,
                      "form sua bot phai dung class mt-16")
        self.assertNotIn('style="margin-top:16px"', form)
        m_css = re.search(r"\.mt-16\s*\{([^}]*)\}", APP_CSS)
        self.assertIsNotNone(m_css, "thieu rule .mt-16 trong APP_CSS")
        self.assertIn("margin-top: 16px", m_css.group(1),
                      ".mt-16 phai giu nguyen khoang cach 16px")


class TestTopbarBrandVaNutTaiLai(unittest.TestCase):
    def test_topbar_khong_con_brand_co_nut_tai_lai(self):
        html = ui_pages.layout("Test", "<p>x</p>", csrf_token="tok")
        self.assertNotIn('class="brand"', html,
                         "topbar van con span brand")
        self.assertNotIn("Bot của tôi</span>", html,
                         "topbar van con chu brand 'Bot của tôi'")
        self.assertIn('<h1>Bot của tôi</h1>',
                      ui_pages.layout("Bot của tôi", "<h1>Bot của tôi</h1>"),
                      "trang chinh phai giu <h1>Bot của tôi</h1>")
        m = re.search(r'<button[^>]*id="stale-reload"[^>]*>', html)
        self.assertIsNotNone(m, "thieu nut #stale-reload canh chip stale")
        self.assertIn('type="button"', m.group(0),
                      "nut Tai lai phai la type=button (khong submit form)")
        self.assertIn("Tải lại", html)
        self.assertNotIn(".topbar .brand", APP_CSS,
                         "rule CSS .topbar .brand phai bi xoa")
        self.assertIn('getElementById("stale-reload")', APP_JS)
        self.assertIn("window.location.reload()", APP_JS,
                      "bam nut Tai lai phai tai lai trang")
        self.assertNotIn("onclick", APP_JS,
                         "JS khong duoc dung handler inline onclick")


class TestCspKhongDoi(unittest.TestCase):
    def test_csp_khong_co_unsafe_inline(self):
        self.assertIn("style-src 'self'", CSP)
        self.assertNotIn("unsafe-inline", CSP,
                         "CAM noi CSP duoi moi hinh thuc")
        self.assertNotIn("unsafe-inline", APP_JS)


if __name__ == "__main__":
    unittest.main()
