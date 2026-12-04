#!/usr/bin/env python3
"""Test kinh mo den chu trang (ban 1.1.0, 04/12/2026).

Chi dao chu nhan: lam mot the; be mat kinh chuyen sang kinh
mo den + chu trang nhu anh mau; thanh truot do noi 100% thi
phong nen noi hoan toan qua kinh.

Pham vi kiem:
1. Khi co phong nen, token kinh den phan lop panel/the/bong
   bong/bao cao o ca 3 muc kinh (dac/vua/nhe); chu chinh va
   chu phu dat tuong phan >= 4,5:1 tren anh nen trang xau
   nhat o do noi 100% (khong lop phu), 50% va 0%.
2. Thanh truot do noi giu nghia: 100% alpha phu 0, 0% alpha
   phu 1; lop kinh van giu do den toi thieu o 100%.
3. Khong co phong nen: token goc giu nguyen (be mat dac hex).
4. Khong style/handler inline moi; phien ban 1.1.0.

unittest, stdlib-only.
"""

import re
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from pc.ui import ui_pages  # noqa: E402
from pc.ui.ui_static import APP_CSS  # noqa: E402


def _tokens(block):
    return dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*([^;]+);", block))


def _block(css, selector):
    match = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
    return match.group(1) if match else ""


def _hex_rgb(hex_color):
    value = hex_color.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def _rgba(text):
    match = re.match(
        r"rgba\((\d+),\s*(\d+),\s*(\d+),\s*([\d.]+)\)", text.strip())
    rgb = tuple(int(match.group(i)) for i in (1, 2, 3))
    return rgb, float(match.group(4))


def _over(fg_rgb, alpha, bg_rgb):
    return tuple(fg_rgb[i] * alpha + bg_rgb[i] * (1 - alpha)
                 for i in range(3))


def _luminance(rgb):
    def channel(c):
        c = c / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(fg_rgb, bg_rgb):
    l1, l2 = _luminance(fg_rgb), _luminance(bg_rgb)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


BG_SEL = 'html[data-bg]:not([data-bg="none"])'
LAYERS = ("--glass-panel", "--glass-card", "--glass-bubble",
          "--glass-bubble-owner", "--glass-report")


def _glass_tokens(level=None):
    tokens = _tokens(_block(APP_CSS, BG_SEL))
    if level:
        tokens.update(_tokens(_block(
            APP_CSS, BG_SEL + '[data-glass="%s"]' % level)))
    return tokens


class TestKinhMoDenTokens(unittest.TestCase):
    def test_dark_glass_layers_all_levels(self):
        for level in (None, "dac", "nhe"):
            tokens = _glass_tokens(level)
            self.assertEqual(tokens["--text"], "#ffffff", level)
            for layer in LAYERS:
                rgb, alpha = _rgba(tokens[layer])
                self.assertLessEqual(max(rgb), 80, (level, layer))
                self.assertGreater(alpha, 0.5, (level, layer))
            # Phan lop: panel trong hon the, the trong hon bong
            # bong, bong bong trong hon bao cao.
            alphas = [_rgba(tokens[layer])[1] for layer in
                      ("--glass-panel", "--glass-card",
                       "--glass-bubble", "--glass-report")]
            self.assertEqual(alphas, sorted(alphas), level)

    def test_no_background_keeps_theme_tokens(self):
        root = _tokens(_block(APP_CSS, ":root"))
        self.assertTrue(root["--surface"].startswith("#"))
        self.assertTrue(root["--surface2"].startswith("#"))
        self.assertEqual(root["--text"], "#292827")

    def test_contrast_worst_case_all_slider_levels(self):
        # Anh nen trang xau nhat; lop phu toan trang theo do
        # noi: 100% alpha 0, 50% alpha 0.5 (kem sang), 0% alpha 1.
        white = (255, 255, 255)
        overlay_rgb, _ = _rgba(_tokens(_block(
            APP_CSS, 'html[data-bg-overlay="50"]'))["--bg-overlay"])
        for level in (None, "dac", "nhe"):
            tokens = _glass_tokens(level)
            for prominence, overlay_alpha in (
                    (100, 0.0), (50, 0.5), (0, 1.0)):
                base = _over(overlay_rgb, overlay_alpha, white)
                for layer in LAYERS:
                    rgb, alpha = _rgba(tokens[layer])
                    bg = _over(rgb, alpha, base)
                    for fg in ("--text", "--gray"):
                        self.assertGreaterEqual(
                            _contrast(_hex_rgb(tokens[fg]), bg), 4.5,
                            (level, prominence, layer, fg))

    def test_slider_prominence_direction_and_glass_floor(self):
        for level, expected in (("100", 0.0), ("50", 0.5),
                                ("0", 1.0)):
            _rgb, alpha = _rgba(_tokens(_block(
                APP_CSS,
                'html[data-bg-overlay="%s"]' % level))["--bg-overlay"])
            self.assertEqual(alpha, expected, level)
        # O do noi 100% lop kinh ro nhat van giu san den de chu
        # trang doc ro (panel >= 0.57 + chu phu #fbfdff).
        nhe = _glass_tokens("nhe")
        self.assertGreaterEqual(_rgba(nhe["--glass-panel"])[1], 0.57)

    def test_blur_caps_keep_background_recognizable(self):
        # Sua 04/12/2026 sau phan hoi chu nhan: blur manh lam
        # hinh nen thanh vet mo. Tran blur: panel 3px, the 5px,
        # bong bong 8px; lop anh nen toan trang khong co blur.
        caps = {"--glass-blur": 3, "--glass-blur-card": 5,
                "--glass-blur-bubble": 8, "--glass-blur-report": 8}
        for level in (None, "dac", "nhe"):
            tokens = _glass_tokens(level)
            for token, cap in caps.items():
                px = int(tokens[token].removesuffix("px"))
                self.assertLessEqual(px, cap, (level, token))
        before = _block(APP_CSS, 'html[data-bg]:not([data-bg="none"]) body::before')
        self.assertNotIn("blur", before)

    def test_report_layer_and_chat_panel_rules(self):
        self.assertIn("background: var(--glass-report)", APP_CSS)
        self.assertIn("background: var(--glass-panel)", APP_CSS)
        self.assertIn("blur(var(--glass-blur-card))", APP_CSS)
        self.assertIn("blur(var(--glass-blur-bubble))", APP_CSS)

    def test_version_and_no_inline(self):
        self.assertEqual(ui_pages.APP_VERSION, "1.1.0")
        html = ui_pages.ui_settings_page_html(
            {}, "tok", appearance={"bg": "anime", "glass": "nhe",
                                   "bg-overlay": "100"},
            photo_bgs=("anime",))
        self.assertIn("Phiên bản 1.1.0", html)
        self.assertNotIn('style="', html)
        self.assertIsNone(re.search(r"\son(click|submit|change)=", html))


if __name__ == "__main__":
    unittest.main()
