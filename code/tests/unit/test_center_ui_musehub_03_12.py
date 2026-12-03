#!/usr/bin/env python3
"""Test goi UI MuseHub 03/12/2026 — nut chuyen sang/toi topbar,
token bo goc/bong mem, khung chat tron chieu cao.

Chu nhan duyet thiet ke minh hoa MuseHub 03/12/2026 + yeu cau
bo sung cho chuyen UI sang/toi de thay. Pham vi muc (b) thu
hep: khong nen anh nguoi dung chon, khong doi route/du lieu.

unittest, stdlib-only. Token CSRF trong test la mau gia ro rang.
"""

import re
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from pc.ui import ui_pages  # noqa: E402
from pc.ui.ui_static import APP_CSS  # noqa: E402

FAKE_CSRF = "TEST-FAKE-CSRF-03-12"


def _css_block(css, selector):
    match = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
    return match.group(1) if match else ""


def _media_block(css, query):
    start = css.index(query)
    open_brace = css.index("{", start)
    depth = 0
    for i in range(open_brace, len(css)):
        if css[i] == "{":
            depth += 1
        elif css[i] == "}":
            depth -= 1
            if depth == 0:
                return css[open_brace + 1:i]
    return ""


def _tokens(block):
    return dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*([^;]+);", block))


def _luminance(hex_color):
    value = hex_color.lstrip("#")
    parts = [int(value[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]

    def channel(c):
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(c) for c in parts)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(fg, bg):
    l1, l2 = _luminance(fg), _luminance(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


class TestThemeToggleTopbar(unittest.TestCase):
    def test_layout_renders_toggle_form(self):
        html = ui_pages.layout("Test", "<p>x</p>",
                               csrf_token=FAKE_CSRF)
        self.assertIn('class="theme-toggle"', html)
        self.assertIn('action="/api/ui-prefs"', html)
        self.assertIn('name="action" value="set-theme"', html)
        self.assertIn('name="csrf_token" value="%s"' % FAKE_CSRF,
                      html)
        self.assertIn('value="light">Sáng</button>', html)
        self.assertIn('value="dark">Tối</button>', html)

    def test_toggle_marks_current_theme(self):
        light = ui_pages.layout("Test", "<p>x</p>",
                                csrf_token=FAKE_CSRF, theme="light")
        self.assertIn('class="theme-toggle-btn is-active" '
                      'aria-pressed="true" type="submit" '
                      'name="theme" value="light"', light)
        dark = ui_pages.layout("Test", "<p>x</p>",
                               csrf_token=FAKE_CSRF, theme="dark")
        self.assertIn('class="theme-toggle-btn is-active" '
                      'aria-pressed="true" type="submit" '
                      'name="theme" value="dark"', dark)

    def test_no_toggle_without_csrf(self):
        html = ui_pages.layout("Test", "<p>x</p>")
        self.assertNotIn('class="theme-toggle"', html)

    def test_toggle_button_touch_target(self):
        rule = _css_block(APP_CSS, ".theme-toggle-btn")
        self.assertIn("min-height: 44px", rule)
        active = _css_block(APP_CSS, ".theme-toggle-btn.is-active")
        self.assertIn("var(--primary-bg)", active)
        self.assertIn("var(--primary-text)", active)

    def test_layout_has_no_inline_style_or_handler(self):
        html = ui_pages.layout("Test", "<p>x</p>",
                               csrf_token=FAKE_CSRF)
        self.assertNotIn('style="', html)
        self.assertIsNone(re.search(r"\son(click|submit|change)=",
                                    html))


class TestRadiusShadowTokens(unittest.TestCase):
    def test_tokens_defined_both_themes(self):
        root = _tokens(_css_block(APP_CSS, ":root"))
        for name in ("--radius-sm", "--radius-md", "--radius-lg",
                     "--radius-pill", "--shadow-soft"):
            self.assertIn(name, root)
        hades = _tokens(_css_block(APP_CSS,
                                   'html[data-theme="hades"]'))
        self.assertIn("--shadow-soft", hades)

    def test_no_hardcoded_radius_left_for_main_surfaces(self):
        self.assertNotIn("border-radius: 16px", APP_CSS)
        self.assertNotIn("border-radius: 12px", APP_CSS)
        self.assertNotIn("border-radius: 999px", APP_CSS)

    def test_card_uses_lg_radius_and_soft_shadow(self):
        rule = _css_block(APP_CSS, ".card")
        self.assertIn("var(--radius-lg)", rule)
        self.assertIn("var(--shadow-soft)", rule)


class TestChatFullHeight(unittest.TestCase):
    def test_desktop_section_flex_full_height(self):
        block = _media_block(APP_CSS, "@media (min-width: 721px)")
        section = _css_block(block, ".center-chat-section")
        self.assertIn("display: flex", section)
        self.assertIn("height: calc(100vh - 266px)", section)
        box = _css_block(block, ".center-chat-section .center-chat-box")
        self.assertIn("flex: 1", box)
        rooms = _css_block(block, ".center-chat-rooms")
        self.assertIn("overflow-y: auto", rooms)

    def test_mobile_keeps_sticky_form_and_40vh_box(self):
        block = _media_block(APP_CSS, "@media (max-width: 720px)")
        box = _css_block(block, ".center-chat-box")
        self.assertIn("height: 40vh", box)
        self.assertIn(".center-chat-form { bottom: 90px; }", APP_CSS)


class TestContrastBothThemes(unittest.TestCase):
    PAIRS = (
        ("--text", "--page"),
        ("--text", "--surface"),
        ("--primary-text", "--primary-bg"),
        ("--secondary-text", "--secondary-bg"),
        ("--text", "--msg-owner-bg"),
        ("--text", "--msg-account-bg"),
    )

    def _theme_tokens(self, dark):
        tokens = _tokens(_css_block(APP_CSS, ":root"))
        if dark:
            tokens.update(_tokens(_css_block(
                APP_CSS, 'html[data-theme="hades"]')))
        return tokens

    def test_key_pairs_meet_45(self):
        for dark in (False, True):
            tokens = self._theme_tokens(dark)
            for fg_name, bg_name in self.PAIRS:
                fg = tokens[fg_name].strip()
                bg = tokens[bg_name].strip()
                if not (fg.startswith("#") and bg.startswith("#")):
                    continue
                ratio = _contrast(fg, bg)
                self.assertGreaterEqual(
                    ratio, 4.5,
                    "%s on %s (dark=%s) = %.2f" % (fg_name, bg_name,
                                                   dark, ratio))


if __name__ == "__main__":
    unittest.main()
