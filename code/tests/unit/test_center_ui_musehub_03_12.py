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
    # (GD1 03/12/2026) Cung mot truy van media co the xuat hien o
    # nhieu khoi (thanh ben + khung chat) — gop tat ca khoi khop
    # truy van thay vi chi khoi dau tien.
    blocks = []
    start = 0
    while True:
        try:
            start = css.index(query, start)
        except ValueError:
            break
        open_brace = css.index("{", start)
        depth = 0
        for i in range(open_brace, len(css)):
            if css[i] == "{":
                depth += 1
            elif css[i] == "}":
                depth -= 1
                if depth == 0:
                    blocks.append(css[open_brace + 1:i])
                    start = i + 1
                    break
        else:
            break
    return "\n".join(blocks)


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
        self.assertIn('class="theme-toggle prefs-draft-form"', html)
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
        # Mẫu bo góc ở Cài đặt giao diện (GĐ4) cố ý giữ giá trị cố
        # định từng nấc (6/16/28px) để xem trước nấc, không phải bề
        # mặt chính — loại các rule mẫu trước khi kiểm.
        css = re.sub(r"\.appearance-radius-sample[^{]*\{[^}]*\}", "",
                     APP_CSS)
        self.assertNotIn("border-radius: 16px", css)
        self.assertNotIn("border-radius: 12px", css)
        self.assertNotIn("border-radius: 999px", css)

    def test_card_uses_lg_radius_and_soft_shadow(self):
        rule = _css_block(APP_CSS, ".card")
        self.assertIn("var(--radius-lg)", rule)
        self.assertIn("var(--shadow-soft)", rule)


class TestChatFullHeight(unittest.TestCase):
    def test_desktop_section_flex_full_height(self):
        # (Bo sung 03/12/2026 21:35 — thay san 900px cua sua loi
        # 19:27) San 900px lam section cao hon vung man hinh con
        # trong o man 1080p thuong: trang phai cuon, o nhap roi
        # xuong duoi mep man hinh thanh the rieng, vung tin nhin
        # thay chi mot phan. Nay section cao tron vung con trong
        # calc(100dvh - 190px) (chrome that sau GD1: thanh tren
        # 69 + h1 67 + dem day 40 + khe 14), san 600px; vung tin
        # san 280px van khong bi ep thanh dai mong.
        # (Sua 22:43 03/12/2026) Tab Chat an tieu de trang/muc
        # khoi dong chay nen chrome con 124px (thanh tren 69 +
        # khe 8 + dem day 40 + du phong 7), khung cao hon.
        block = _media_block(APP_CSS, "@media (min-width: 721px)")
        section = _css_block(block, ".center-chat-section")
        self.assertIn("display: flex", section)
        self.assertIn("height: calc(100dvh - 124px)", section)
        self.assertIn("body.has-chat-tab > h1", block)
        self.assertIn("min-height: 600px", section)
        box = _css_block(block, ".center-chat-section .center-chat-box")
        self.assertIn("flex: 1", box)
        self.assertIn("min-height: 280px", box)
        rooms = _css_block(block, ".center-chat-rooms")
        self.assertIn("overflow-y: auto", rooms)
        form = _css_block(block, ".center-chat-form")
        self.assertIn("position: static", form)

    def test_desktop_message_area_cannot_be_crushed(self):
        # Wrap + hop co san 280px (khong con min-height: 0 o
        # wrap): phan co dinh vuot san section thi cot chat
        # tran xuong (trang cuon) thay vi ep vung tin thanh dai
        # mong. Layout/main giu min-height: 0 de chuoi chieu cao
        # xac dinh cho cuon noi bo cua hop + cot phong.
        block = _media_block(APP_CSS, "@media (min-width: 721px)")
        layout = _css_block(block, ".center-chat-layout")
        self.assertIn("flex: 1", layout)
        self.assertIn("min-height: 0", layout)
        main = _css_block(block, ".center-chat-main")
        self.assertIn("flex-direction: column", main)
        self.assertIn("min-height: 0", main)
        wrap = _css_block(block, ".center-chat-box-wrap")
        self.assertIn("flex: 1", wrap)
        self.assertIn("min-height: 280px", wrap)
        self.assertNotIn("min-height: 0", wrap)
        # San section phai du phan co dinh da rut gon + san hop:
        # 600px lon hon san hop 280px cong ngan sach co dinh toi
        # thieu (h2 + dau phong + o loc + form rut gon ~320px).
        section = _css_block(block, ".center-chat-section")
        section_min = int(re.search(r"min-height:\s*(\d+)px",
                                    section).group(1))
        self.assertGreaterEqual(section_min, 280 + 320)

    def test_scroll_button_and_pill_fit_inside_wrap(self):
        # Nut Ve cuoi (bottom 25 + cao 44) va vien tin moi
        # (bottom 81 + cao toi thieu 36) phai nam gon trong
        # wrap san 320px — khong tran len de o loc nguoi gui
        # nam tren wrap (loi nghiem thu 19:27-19:29).
        block = _media_block(APP_CSS, "@media (min-width: 721px)")
        wrap = _css_block(block, ".center-chat-box-wrap")
        wrap_min = int(re.search(r"min-height:\s*(\d+)px",
                                 wrap).group(1))
        button = _css_block(APP_CSS, ".center-scroll-bottom")
        btn_bottom = int(re.search(r"bottom:\s*(\d+)px",
                                   button).group(1))
        btn_height = int(re.search(r"height:\s*(\d+)px",
                                   button).group(1))
        pill = _css_block(APP_CSS, ".center-new-pill")
        pill_bottom = int(re.search(r"bottom:\s*(\d+)px",
                                    pill).group(1))
        pill_height = int(re.search(r"min-height:\s*(\d+)px",
                                    pill).group(1))
        self.assertLess(btn_bottom + btn_height, wrap_min)
        self.assertLess(pill_bottom + pill_height, wrap_min)
        # Wrap van la khung neo absolute (position: relative).
        wrap_base = _css_block(APP_CSS, ".center-chat-box-wrap")
        self.assertIn("position: relative", wrap_base)
        self.assertIn("position: absolute", button)
        self.assertIn("position: absolute", pill)

    def test_chat_html_filter_outside_wrap_form_after_wrap(self):
        # Cau truc HTML: o loc nguoi gui nam TREN wrap (ngoai
        # wrap), hop + vien + nut Ve cuoi nam TRONG wrap, o
        # nhap nam SAU wrap (dinh day cot chat, ngoai fragment).
        html = ui_pages.center_chat_tab_html(
            rooms=[], current_room="chung", room_label="Chung",
            messages=[], account_names={}, task_titles={},
            chat_limit=50, has_more=False, oldest_seq=None,
            newest_seq=None, unread_counts={}, mention_rooms=set(),
            typing_rooms=set(), typing_names=[],
            csrf_token=FAKE_CSRF, draft="", archived=False,
            client_key="TEST-CLIENT-KEY",
            recipients=[("acc-a", "Tai khoan A")],
            filter_senders=[("acc-a", "Tai khoan A")])
        filter_pos = html.index('class="center-sender-filter"')
        wrap_pos = html.index('class="center-chat-box-wrap"')
        form_pos = html.index("<h2>Hỏi qua trung tâm</h2>")
        self.assertLess(filter_pos, wrap_pos)
        self.assertLess(wrap_pos, form_pos)
        wrap_segment = html[wrap_pos:form_pos]
        self.assertIn('id="center-chat-box"', wrap_segment)
        self.assertIn('id="center-new-pill"', wrap_segment)
        self.assertIn('id="center-scroll-bottom"', wrap_segment)
        self.assertNotIn('class="center-sender-filter"',
                         wrap_segment)
        self.assertNotIn('class="center-chat-form"', wrap_segment)
        form_segment = html[form_pos:]
        self.assertIn('class="center-chat-form"', form_segment)
        self.assertIn("Gửi cho:", form_segment)

    def test_mobile_keeps_sticky_form_and_40vh_box(self):
        block = _media_block(APP_CSS, "@media (max-width: 720px)")
        box = _css_block(block, ".center-chat-box")
        self.assertIn("height: 40vh", box)
        self.assertIn(".center-chat-form { bottom: 90px; }", APP_CSS)


class TestThemeReturnPathStructure(unittest.TestCase):
    """Duong quay lai sau doi theme (sua loi 03/12/2026).

    Phan hanh vi day du (tang response gan ``next``, redirect
    giu query, tu choi open redirect) nam o
    test_center_t3k.py vi can UiApp; o day chi ghim cau truc:
    form topbar van la form POST thuong toi /api/ui-prefs va
    header bao mat khong bi noi long de lay Referer (nguyen
    nhan goc: Referrer-Policy: no-referrer chan Referer nen
    duong du phong theo Referer khong chay tren trinh duyet
    that).
    """

    def test_topbar_form_posts_to_ui_prefs(self):
        html = ui_pages.layout("Test", "<p>x</p>",
                               csrf_token=FAKE_CSRF)
        form_at = html.index('class="theme-toggle prefs-draft-form"')
        form = html[form_at:html.index("</form>", form_at)]
        self.assertIn('method="post"', form)
        self.assertIn('action="/api/ui-prefs"', form)
        self.assertIn('name="action" value="set-theme"', form)

    def test_referrer_policy_not_weakened(self):
        source = (REPO_ROOT / "pc" / "ui" / "ui_app.py").read_text(
            encoding="utf-8")
        self.assertIn('"Referrer-Policy": "no-referrer"', source)
        self.assertIn("_safe_internal_next", source)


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
