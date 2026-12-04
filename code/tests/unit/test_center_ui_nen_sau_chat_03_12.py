#!/usr/bin/env python3
"""Test nen sau khung chat + do noi phong nen (03/12/2026 23:20-23:22).

Pham vi:
1. Khi co phong nen (anh co san hoac anh tu tai), cot chat va
   vung tin nhan trong tab Chat trong suot/kinh nhe de anh nen
   hien qua sau bong bong; hop tinh trang chi tiet viec ngoai
   section giu dac.
2. Bong bong + chip file van dac (token hex) va chu chinh/phu
   tren bong bong dat tuong phan >= 4,5:1 ca theme sang/toi o
   moi muc do noi; chu ngoai bong bong trong khung chat nam
   tren be mat dac.
3. Thanh truot la DO NOI phong nen: 100% nen hien hoan toan
   (alpha phu 0), 0% nen diu nhat (alpha phu 1), nhan + thang
   ghi ro hai chieu; ap cho ca phong chung va phong rieng qua
   cung duong render tab Chat.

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


def _rule_after(css, needle):
    start = css.index(needle)
    open_brace = css.index("{", start)
    close_brace = css.index("}", open_brace)
    return css[open_brace + 1:close_brace]


def _hex_rgb(hex_color):
    value = hex_color.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def _rgba(text):
    match = re.match(
        r"rgba\((\d+),\s*(\d+),\s*(\d+),\s*([\d.]+)\)", text.strip())
    rgb = tuple(int(match.group(i)) for i in (1, 2, 3))
    return rgb, float(match.group(4))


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


class TestNenSauChatCss(unittest.TestCase):
    def test_chat_message_area_transparent_only_inside_section(self):
        # Ban 1.1.0: cot chat la lop kinh panel den mo (nen noi
        # qua kinh), hop tin trong suot tren lop panel do.
        main = _block(
            APP_CSS,
            'html[data-bg]:not([data-bg="none"]) '
            '.center-chat-section .center-chat-main')
        self.assertIn("background: var(--glass-panel)", main)
        self.assertIn("backdrop-filter: blur(var(--glass-blur))", main)
        box = _block(
            APP_CSS,
            'html[data-bg]:not([data-bg="none"]) '
            '.center-chat-section .center-chat-box')
        self.assertIn("background: transparent", box)
        # Hop tinh trang chi tiet viec ngoai section giu dac:
        # quy tac goc van la var(--surface), khong co quy tac
        # trong suot nao nham thang .center-chat-box--static.
        base = _block(APP_CSS, ".center-chat-box")
        self.assertIn("background: var(--surface)", base)
        self.assertNotIn(
            'html[data-bg]:not([data-bg="none"]) '
            '.center-chat-box--static', APP_CSS)

    def test_non_bubble_chat_text_on_opaque_surfaces(self):
        grouped = _rule_after(
            APP_CSS,
            'html[data-bg]:not([data-bg="none"]) '
            '.center-chat-section .center-chat-room-head')
        self.assertIn("background: var(--surface)", grouped)
        for selector in (
                '.center-chat-section .center-sender-filter',
                '.center-chat-section .center-chat-form'):
            self.assertIn(
                'html[data-bg]:not([data-bg="none"]) ' + selector,
                APP_CSS, selector)
        stopped = _block(
            APP_CSS,
            'html[data-bg]:not([data-bg="none"]) '
            '.center-chat-section .center-round-stopped')
        self.assertIn("background: var(--surface)", stopped)
        oldest = _block(
            APP_CSS,
            'html[data-bg]:not([data-bg="none"]) '
            '.center-chat-section .center-oldest-line')
        self.assertIn("background: var(--surface)", oldest)
        self.assertIn("color: var(--text)", oldest)

    def test_bubbles_opaque_and_contrast_both_themes(self):
        # Khong co nen: bong bong dung token dac (hex) nhu cu.
        self.assertIn("background: var(--surface)",
                      _block(APP_CSS, ".msg"))
        self.assertIn("background: var(--msg-owner-bg)", APP_CSS)
        self.assertIn("background: var(--msg-account-bg)", APP_CSS)
        self.assertIn("background: var(--surface)",
                      _rule_after(APP_CSS, "\n.center-file-chip {"))
        light = _tokens(_block(APP_CSS, ":root"))
        dark = dict(light)
        dark.update(_tokens(_block(APP_CSS, 'html[data-theme="hades"]')))
        for name, tokens in (("sang", light), ("toi", dark)):
            for surface in ("--surface", "--surface2",
                            "--msg-owner-bg", "--msg-account-bg"):
                self.assertTrue(
                    tokens[surface].startswith("#"), (name, surface))
                bg = _hex_rgb(tokens[surface])
                for fg in ("--text", "--gray"):
                    self.assertGreaterEqual(
                        _contrast(_hex_rgb(tokens[fg]), bg), 4.5,
                        (name, fg, surface))
            # Ten chu nhan (accent) tren bong bong chu nhan.
            self.assertGreaterEqual(
                _contrast(_hex_rgb(tokens["--accent"]),
                          _hex_rgb(tokens["--msg-owner-bg"])),
                4.5, (name, "accent"))
        # Co nen (ban 1.1.0): bong bong la kinh den mo; ghep lop
        # kinh len anh nen trang xau nhat o do noi 100% (khong
        # lop phu) van dat >= 4,5:1 cho chu chinh + chu phu.
        glass = _tokens(_block(
            APP_CSS, 'html[data-bg]:not([data-bg="none"])'))
        for token in ("--glass-bubble", "--glass-bubble-owner"):
            rgb, alpha = _rgba(glass[token])
            bg = tuple(rgb[i] * alpha + 255 * (1 - alpha)
                        for i in range(3))
            for fg in ("--text", "--gray"):
                self.assertGreaterEqual(
                    _contrast(_hex_rgb(glass[fg]), bg), 4.5,
                    (token, fg))

    def test_prominence_alpha_direction(self):
        # 100% do noi -> alpha phu 0 (nen hien hoan toan);
        # 0% -> alpha 1 (nen diu nhat); 60% -> alpha 0.4.
        for level, expected in (("100", 0.0), ("0", 1.0),
                                ("60", 0.4), ("50", 0.5)):
            _rgb, alpha = _rgba(_tokens(_block(
                APP_CSS,
                'html[data-bg-overlay="%s"]' % level))["--bg-overlay"])
            self.assertEqual(alpha, expected, level)
            _rgb, alpha_dark = _rgba(_tokens(_block(
                APP_CSS,
                'html[data-theme="hades"][data-bg-overlay="%s"]'
                % level))["--bg-overlay"])
            self.assertEqual(alpha_dark, expected, level)


class TestNenSauChatRender(unittest.TestCase):
    def _chat_html(self, room, label):
        rooms = [
            {"room": "chung", "display_name": "Khung chung",
             "account_id": None},
            {"room": "dm:muse-1996", "display_name": "muse@1996",
             "account_id": "muse-1996"},
        ]
        return ui_pages.center_chat_tab_html(
            rooms, room, label, [], {}, {}, 50, False, None, None,
            {}, set(), set(), [], "csrf-test", "", False, "client-test",
            recipients=[], filter_senders=[])

    def test_common_and_dm_rooms_share_chat_section(self):
        for room, label in (("chung", "Khung chung"),
                            ("dm:muse-1996", "muse@1996")):
            html = self._chat_html(room, label)
            self.assertIn('<section class="center-chat-section', html,
                          room)
            self.assertIn('data-room="%s"' % room, html, room)
            self.assertIn('class="center-chat-box"', html, room)
            self.assertIn('class="center-oldest-line"', html, room)
            self.assertIn('class="center-sender-filter"', html, room)

    def test_settings_slider_prominence_wording(self):
        html = ui_pages.ui_settings_page_html(
            {}, "csrf-test",
            appearance={"bg": "vu-tru", "bg-overlay": "100"},
            photo_bgs=("vu-tru",))
        self.assertIn("Độ nổi phông nền", html)
        self.assertIn("0% (nền dịu nhất)", html)
        self.assertIn("100% (nền hiện rõ nhất)", html)
        self.assertIn("Kéo sang phải để phông nền nổi rõ hơn", html)
        self.assertIn("vùng tin nhắn trong khung chat", html)
        self.assertIn('for="bg-overlay">100%</output>', html)
        self.assertNotIn("Độ mờ lớp nền", html)


if __name__ == "__main__":
    unittest.main()
