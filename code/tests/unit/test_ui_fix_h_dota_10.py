#!/usr/bin/env python3
"""Test dot A #10 (21/11) — nut "Gửi" tab Chat bi thanh tab day che
tren mobile 390px + kiem tra nut "▾ Đóng" tab Tất cả / Cảnh báo.

Can cu (NGHIEN-CUU-DE-XUAT-CAI-TIEN-AGENT-PC-21-11.md #10, doi chieu
code that trong cay Muse):
- Thanh tab mobile: co dinh (fixed), bottom: 10px, z-index: 10; cao
  68px = .tab min-height 54px + padding doc .tabs 6px x 2 + vien
  1px x 2 (khop so do PC: rect [10,766,370,68] o 390px) -> chiem
  78px day viewport (10 + 68).
- Form chat cu: sticky bottom: 0, z-index: 1 (tab 10 > form 1) ->
  nut "Gửi" rect [306,769,72,52] nam gon trong vung tab, bam khong an.
- Cach sua: chi tren mobile (<=699px, dung media query voi tab co
  dinh), day form len bottom: 90px = 78px + khe 12px; desktop giu
  bottom: 0 vi tab desktop in-flow, khong co dinh.
- Nut "▾ Đóng": KHONG sua — nut in-flow trong .node-head, khong
  sticky/fixed; trang chinh mang body_class="has-tabs" voi
  padding-bottom: 130px tren mobile, lon hon vung tab 78px nen khi
  cuon het co nut van cach mep tren tab 52px (130 - 78). Test duoi
  khang dinh cac can cu do thay vi sua bua.

unittest, stdlib-only, test mo phong (doc CSS/HTML server render —
doi khong co trinh duyet that). Can kiem live bang trinh duyet that
sau khi ap va theo quyet D8 (ca 2 theme, 1600px + 390px). Chi test
moi — khong sua test file cua nguoi khac. Khong secret that.
"""

import re
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from pc.ui.ui_static import APP_CSS  # noqa: E402
from pc.ui.ui_pages import (  # noqa: E402
    center_chat_form_html,
    dashboard_page_html,
    node_section_html,
    node_toggle_form_html,
)

# So do that tu code (xem docstring module): tab 68px + bottom 10px.
TAB_HEIGHT_PX = 68
TAB_BOTTOM_PX = 10
TAB_ZONE_PX = TAB_HEIGHT_PX + TAB_BOTTOM_PX  # 78px day viewport.
FORM_BOTTOM_PX = 90  # Con so chot: 78 + khe 12px.
BODY_BOTTOM_PADDING_PX = 130


def _strip_comments(css):
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _css_block(css, selector):
    """Khoi luat CSS cua 1 selector cap cao nhat (da bo comment)."""
    css = _strip_comments(css)
    match = re.search(re.escape(selector) + r"\s*\{([^}]*)\}",
                      css, re.S)
    return match.group(1) if match else ""


def _media_blocks(css, query):
    """Tat ca khoi @media <query> (dem ngoac nhon, lay dung noi dung)."""
    css = _strip_comments(css)
    blocks = []
    needle = "@media (%s)" % query
    start = 0
    while True:
        idx = css.find(needle, start)
        if idx == -1:
            break
        brace = css.find("{", idx)
        depth = 0
        for pos in range(brace, len(css)):
            if css[pos] == "{":
                depth += 1
            elif css[pos] == "}":
                depth -= 1
                if depth == 0:
                    blocks.append(css[brace + 1:pos])
                    start = pos + 1
                    break
        else:
            break
    return blocks


def _px(block, prop):
    match = re.search(re.escape(prop) + r":\s*(\d+)px", block)
    return int(match.group(1)) if match else None


# ---------------------------------------------------------------------------
# Nut "Gửi" — sua form chat
# ---------------------------------------------------------------------------

class TestChatFormBottomOffset(unittest.TestCase):
    def test_base_form_still_sticky_bottom_zero(self):
        # Desktop khong doi: form van sticky bottom: 0 (tab desktop
        # in-flow, khong co dinh nen khong can day len).
        block = _css_block(APP_CSS, ".center-chat-form")
        self.assertTrue(block, "không tìm thấy .center-chat-form")
        self.assertIn("position: sticky", block)
        self.assertIn("bottom: 0", block)
        self.assertIn("z-index: 1", block)

    def test_mobile_override_bottom_90px(self):
        # Chi trong media mobile moi co override bottom: 90px.
        blocks = _media_blocks(APP_CSS, "max-width: 699px")
        self.assertTrue(blocks, "không tìm thấy @media (max-width: 699px)")
        found = any(
            re.search(r"\.center-chat-form\s*\{\s*bottom:\s*90px;\s*\}",
                      b) for b in blocks)
        self.assertTrue(
            found,
            "thiếu override mobile .center-chat-form { bottom: 90px; }")

    def test_tab_height_derived_from_css_is_68px(self):
        # Cao tab = .tab min-height 54 + padding doc .tabs 6x2 +
        # vien 1x2 = 68 — khop so do PC (rect cao 68px), khong phai
        # so chep tu bao cao.
        # GC-03 (audit đợt A 21/11): phép suy ra 68px phụ thuộc ngầm
        # vào box-sizing: border-box — nếu rule này đổi, tab thành
        # 84px và khe 90px chỉ còn 6px. Ghim rõ ràng ở đây.
        star = _css_block(APP_CSS, "*")
        self.assertIn("box-sizing: border-box", star)
        tab = _css_block(APP_CSS, ".tab")
        tabs = _css_block(APP_CSS, ".tabs")
        self.assertEqual(_px(tab, "min-height"), 54)
        self.assertEqual(_px(tabs, "padding"), 6)
        border = re.search(r"border:\s*1px", tabs)
        self.assertIsNotNone(border, ".tabs phải có viền 1px")
        height = 54 + 2 * 6 + 2 * 1
        self.assertEqual(height, TAB_HEIGHT_PX)

    def test_mobile_tab_is_fixed_bottom_10_z10(self):
        blocks = _media_blocks(APP_CSS, "max-width: 699px")
        tabs_block = ""
        for b in blocks:
            tabs_block = _css_block(b, ".tabs")
            if tabs_block:
                break
        self.assertTrue(tabs_block, "không tìm thấy .tabs mobile")
        self.assertIn("position: fixed", tabs_block)
        self.assertEqual(_px(tabs_block, "bottom"), TAB_BOTTOM_PX)
        self.assertIn("z-index: 10", tabs_block)

    def test_clearance_gap_is_12px(self):
        # Form day 90px > vung tab 78px (10 + 68): nut "Gửi" o day
        # form nam tren mep tren tab 12px, khong bi che nua.
        self.assertEqual(TAB_ZONE_PX, 78)
        self.assertGreater(FORM_BOTTOM_PX, TAB_ZONE_PX)
        self.assertEqual(FORM_BOTTOM_PX - TAB_ZONE_PX, 12)

    def test_send_button_hit_area_at_least_40px(self):
        # Skill uxui-pro-max / accessibility-testing: vung bam >= 40px.
        # Nut chung min-height/min-width 52px; hang nut form chat
        # khong thu nho lai.
        button = _css_block(APP_CSS, "button, .btn")
        self.assertGreaterEqual(_px(button, "min-height"), 40)
        self.assertGreaterEqual(_px(button, "min-width"), 40)
        row_button = _css_block(APP_CSS, ".chat-form-row button")
        self.assertNotIn("min-height", row_button)
        self.assertNotIn("min-width", row_button)

    def test_send_button_rendered_in_chat_form(self):
        html = center_chat_form_html("TEST-FAKE-CSRF", room="chung")
        self.assertIn(
            '<button class="primary-action" type="submit">Gửi</button>',
            html)
        self.assertIn('class="center-chat-form"', html)
        # CSP nghiem: khong style inline trong form render ra.
        self.assertNotIn('style="', html)


# ---------------------------------------------------------------------------
# Nut "▾ Đóng" — da kiem, KHONG can sua
# ---------------------------------------------------------------------------

class TestCloseButtonNotCovered(unittest.TestCase):
    def test_node_toggle_is_in_flow_not_fixed_or_sticky(self):
        # Nut toggle nam trong .node-head (in-flow): cuon trang thi
        # nut cuon theo, khong bi dinh duoi thanh tab nhu form chat.
        block = _css_block(APP_CSS, ".node-toggle")
        self.assertTrue(block, "không tìm thấy .node-toggle")
        self.assertNotIn("position: fixed", block)
        self.assertNotIn("position: sticky", block)

    def test_node_toggle_renders_close_label(self):
        # Node dang mo -> nut "▾ Đóng" (collapsed=False).
        html = node_toggle_form_html("activity", False,
                                     "TEST-FAKE-CSRF", "/?tab=all")
        self.assertIn('class="node-toggle"', html)
        self.assertIn("▾ Đóng", html)
        self.assertNotIn('style="', html)

    def test_node_section_renders_toggle(self):
        # Cung duong render tab Tất cả / Cảnh báo dung: node co nut
        # toggle trong tieu de.
        html = node_section_html("activity", "Hoạt động mới nhất",
                                 "<p>nội dung</p>", {},
                                 "TEST-FAKE-CSRF", "/?tab=all")
        self.assertIn('class="node-toggle"', html)
        self.assertIn("▾ Đóng", html)

    def test_body_bottom_padding_clears_tab_zone_at_max_scroll(self):
        # Trang chinh mobile: padding-bottom 130px > vung tab 78px
        # nen khi cuon het co, phan tu in-flow cuoi cung van cach
        # mep tren tab 52px (130 - 78) — nut "▾ Đóng" khong bi che.
        blocks = _media_blocks(APP_CSS, "max-width: 699px")
        padding = None
        for b in blocks:
            body_block = _css_block(b, "body.has-tabs")
            if body_block:
                padding = _px(body_block, "padding-bottom")
        self.assertEqual(padding, BODY_BOTTOM_PADDING_PX)
        self.assertGreater(padding, TAB_ZONE_PX)
        self.assertEqual(padding - TAB_ZONE_PX, 52)

    def test_dashboard_page_uses_has_tabs_body_class(self):
        # Ca tab Tất cả lan Cảnh báo deu la trang chinh nay (/?tab=...)
        # nen dem 130px ap cho ca hai tab.
        html = dashboard_page_html("<p>frag</p>", "TEST-FAKE-CSRF")
        self.assertIn('class="has-tabs"', html)

    def test_node_toggle_hit_area_at_least_40px(self):
        block = _css_block(APP_CSS, ".node-toggle")
        self.assertGreaterEqual(_px(block, "min-height"), 40)
        self.assertGreaterEqual(_px(block, "min-width"), 40)


if __name__ == "__main__":
    unittest.main()
