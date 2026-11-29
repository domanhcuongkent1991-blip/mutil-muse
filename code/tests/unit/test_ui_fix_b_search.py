#!/usr/bin/env python3
"""Test sua P1 sau audit PC vong lon v0.6.0 — thanh vien B.

- O tim kiem #q-filter giu gia tri sau poll (cach (b): refreshOne()
  luu/khoi phuc value + focus trong ui_static.py).
- .node-badge co margin-left: 6px (het dinh chu).

unittest, stdlib-only, render HTML that + assert chuoi/CSS/JS
(theo mau tests/unit/test_center_t3i.py). Khong secret that.
"""

import re
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from pc.ui import ui_pages  # noqa: E402
from pc.ui.ui_static import APP_CSS, APP_JS  # noqa: E402


class TestRefreshOneRestoresSearchValue(unittest.TestCase):
    """(b) APP_JS: refreshOne() luu/khoi phuc value + focus."""

    def test_refresh_one_saves_field_values_before_fetch(self):
        # Luu truoc khi fetch: quet input/select/textarea theo id.
        self.assertIn("var savedValues = {};", APP_JS)
        self.assertIn(
            'el.querySelectorAll("input, select, textarea")', APP_JS)
        self.assertIn(
            "savedValues[formFields[i].id] = formFields[i].value;",
            APP_JS)

    def test_refresh_one_restores_values_and_focus_after_replace(self):
        # Khoi phuc sau khi thay innerHTML: gan lai value theo id,
        # chi gan select khi gia tri con trong options, focus lai
        # phan tu dang focus truoc do.
        self.assertIn("savedNode.value = savedValues[savedId];", APP_JS)
        self.assertIn("var savedFocusId = null;", APP_JS)
        self.assertIn("focusNode.focus();", APP_JS)
        self.assertIn("hasOption", APP_JS)

    def test_refresh_one_still_skips_while_typing(self):
        # Dang go (focus) thi van de yen nhu cu: guard hasFocus()
        # ca truoc fetch lan sau khi fetch ve (nguoi dung bat dau
        # go trong luc fetch dang chay).
        self.assertIn("if (hasFocus(el)) {", APP_JS)
        self.assertGreaterEqual(APP_JS.count("if (hasFocus(el)) {"), 2)


class TestSearchInputKeepsValue(unittest.TestCase):
    """O tim kiem sau khi render van giu thuoc tinh value da nhap."""

    def test_filter_bar_renders_typed_query(self):
        html = ui_pages.activity_filter_bar_html(
            "all", [("bot-a", "Bot A")], "", "all", "xin chào")
        self.assertIn('id="q-filter"', html)
        self.assertIn('value="xin chào"', html)

    def test_dashboard_fragment_renders_typed_query(self):
        # Render fragment that (overview) voi q da co: #q-filter
        # nam trong fragment, value phai la q da nhap.
        html = ui_pages.overview_fragment_html(
            [], [], 0, {}, "TEST-CSRF", {}, {},
            {"q": "xin chào", "bot": "", "dir": "all", "account": ""})
        self.assertIn('id="q-filter"', html)
        self.assertIn('value="xin chào"', html)

    def test_filter_bar_keeps_selected_bot(self):
        # Cung co che luu/khoi phuc ap cho select: bot da chon
        # van duoc render selected.
        html = ui_pages.activity_filter_bar_html(
            "all", [("bot-a", "Bot A"), ("bot-b", "Bot B")],
            "bot-b", "all", "")
        self.assertIn('id="bot-filter"', html)
        self.assertIn('<option value="bot-b" selected>', html)


class TestNodeBadgeGap(unittest.TestCase):
    """CSS .node-badge co margin-left: 6px (het dinh chu)."""

    def test_node_badge_has_margin_left_6px(self):
        match = re.search(r"\.node-badge\s*\{[^}]*\}", APP_CSS)
        self.assertIsNotNone(match, ".node-badge khong co trong APP_CSS")
        self.assertIn("margin-left: 6px", match.group(0))

    def test_node_badge_keeps_padding(self):
        match = re.search(r"\.node-badge\s*\{[^}]*\}", APP_CSS)
        self.assertIsNotNone(match)
        self.assertIn("padding: 1px 8px", match.group(0))


if __name__ == "__main__":
    unittest.main()
