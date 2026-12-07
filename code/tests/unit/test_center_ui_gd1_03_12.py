#!/usr/bin/env python3
"""Test GĐ1 giao diện toàn bộ 03/12/2026 — khung chung + hạ tầng
cài đặt giao diện.

Phạm vi: thanh bên 264px/72px theo khóa ``sidebar``, thanh trên
gọn + segmented Sáng/Tối giữ tab, thanh đáy mobile 6 mục, 7 khóa
giao diện phía máy chủ (giá trị lạ -> 400), theme ``system`` bằng
media query, tương phản 4 màu nhấn × 2 theme ≥ 4.5:1, route nền
preset cùng nguồn, nháp chat sống qua đổi giao diện/thanh bên.

unittest, stdlib-only. Mật khẩu/token trong test là mẫu giả rõ ràng.
"""

import base64
import json
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import urlencode

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from pc.center import center_store  # noqa: E402
from pc.ui import ui_app, ui_auth, ui_pages, ui_store  # noqa: E402
from pc.ui.ui_static import APP_CSS, BG_IMAGES_B64  # noqa: E402

PASSWORD = "mat-khau-gia-gd1-03-12"


def _tokens(block):
    return dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*([^;]+);", block))


def _block(css, selector):
    match = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
    return match.group(1) if match else ""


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


class Gd1Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "config").mkdir()
        (self.root / "secrets").mkdir()
        (self.root / "data" / "bot-a").mkdir(parents=True)
        (self.root / "ui-config").mkdir()
        (self.root / "registry.json").write_text(json.dumps({
            "version": 1,
            "bots": {"bot-a": {"bot_id": "bot-a", "platform": "zalo",
                               "display_name": "Bot A", "enabled": True,
                               "paused": False,
                               "awaiting_muse_sync": False,
                               "token_pending_verification": False}}}),
            encoding="utf-8")
        (self.root / "ui-config" / "accounts.json").write_text(
            json.dumps({"version": 1, "accounts": {
                "muse-chinh": {"display_name": "Muse chính",
                               "center_participating": True}}}),
            encoding="utf-8")
        for kind in ("fetch", "push"):
            (self.root / "secrets" /
             ("center-muse-chinh.%s_secret" % kind)).write_text(
                "TEST-FAKE-SECRET-%s\n" % kind, encoding="utf-8")
        hashed = ui_auth.hash_password(PASSWORD, n=2 ** 10, r=8, p=1)
        (self.root / "ui-config" / "password.hash").write_text(
            hashed + "\n", encoding="utf-8")
        self.app = ui_app.UiApp(
            self.root,
            unit_runner=lambda a, b: (0, ""),
            unit_status_fn=lambda bot_id: "active",
            tailscale_fn=lambda: {"up": True, "ip": "100.64.0.5"},
            log_fn=lambda bot_id, limit=50: ["log ok"],
            verify_fn=lambda p, u, t: (True, {"id": "1", "name": "Bot"}),
            gateway_status_fn=lambda: "active")
        self.center = center_store.CenterStore(self.root)

    def prefs_path(self):
        return self.root / "ui-config" / "ui_prefs.json"

    def audit_entries(self):
        path = self.root / "ui-config" / "audit.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in
                path.read_text(encoding="utf-8").splitlines()
                if line.strip()]

    def request(self, method, path, form=None, headers=None, query=None):
        body = b""
        hdrs = dict(headers or {})
        if form is not None:
            body = urlencode(form).encode("utf-8")
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        return ui_app.Request(method, path, query=query or {},
                              headers=hdrs, body=body,
                              client_ip="127.0.0.1")

    def login(self):
        resp = self.app.handle(self.request("GET", "/login"))
        csrf = re.search(rb'name="login_csrf" value="([^"]+)"',
                         resp.body).group(1).decode()
        cookie = resp.headers["Set-Cookie"].split(";")[0]
        resp = self.app.handle(self.request(
            "POST", "/login",
            form={"password": PASSWORD, "login_csrf": csrf},
            headers={"Cookie": cookie}))
        self.assertEqual(resp.status, 302, resp.body[:200])
        session_cookie = resp.headers["Set-Cookie"].split(";")[0]
        resp = self.app.handle(self.request(
            "GET", "/", headers={"Cookie": session_cookie}))
        csrf_token = re.search(
            rb'name="csrf_token" value="([^"]+)"',
            resp.body).group(1).decode()
        return session_cookie, csrf_token

    def get(self, path, session_cookie, query=None):
        return self.app.handle(self.request(
            "GET", path, headers={"Cookie": session_cookie},
            query=query or {}))

    def post_prefs(self, session_cookie, csrf_token, form):
        payload = dict(form)
        payload["csrf_token"] = csrf_token
        return self.app.handle(self.request(
            "POST", "/api/ui-prefs", form=payload,
            headers={"Cookie": session_cookie}))


class TestAppearanceStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "ui-config").mkdir()

    def test_defaults_when_missing(self):
        appearance = ui_store.load_ui_appearance(self.root)
        self.assertEqual(appearance["theme"], "light")
        for key, default in ui_store.UI_APPEARANCE_DEFAULTS.items():
            self.assertEqual(appearance[key], default, key)

    def test_set_appearance_round_trip_and_preserves(self):
        ui_store.set_ui_theme(self.root, "dark")
        ui_store.modify_ui_prefs(
            self.root, lambda prefs: prefs.__setitem__("activity", True))
        old, new = ui_store.set_ui_appearance(
            self.root, {"accent": "xanh-ngoc", "sidebar": "rail"})
        self.assertEqual(old["accent"], "tim")
        self.assertEqual(new["accent"], "xanh-ngoc")
        appearance = ui_store.load_ui_appearance(self.root)
        self.assertEqual(appearance["theme"], "dark")
        self.assertEqual(appearance["sidebar"], "rail")
        self.assertTrue(ui_store.load_ui_prefs(self.root)["activity"])

    def test_invalid_value_rejected_without_write(self):
        ui_store.set_ui_appearance(self.root, {"accent": "hong-dam"})
        path = self.root / "ui-config" / "ui_prefs.json"
        before = path.read_bytes()
        with self.assertRaises(ValueError):
            ui_store.set_ui_appearance(self.root, {"accent": "cam"})
        with self.assertRaises(ValueError):
            ui_store.set_ui_appearance(self.root, {"khoa-la": "x"})
        self.assertEqual(path.read_bytes(), before)

    def test_strange_value_on_disk_falls_back(self):
        path = self.root / "ui-config" / "ui_prefs.json"
        path.write_text(json.dumps({
            "version": 1, "collapsed": {}, "theme": "system",
            "accent": "khong-co", "glass": "nhe"}), encoding="utf-8")
        appearance = ui_store.load_ui_appearance(self.root)
        self.assertEqual(appearance["theme"], "system")
        self.assertEqual(appearance["accent"], "tim")
        # Khóa mức kính đã bỏ 04/12/2026: giá trị cũ trên đĩa
        # bị bỏ qua, không còn trong appearance.
        self.assertNotIn("glass", appearance)

    def test_reset_appearance_keeps_theme_and_sidebar(self):
        ui_store.set_ui_theme(self.root, "system")
        ui_store.set_ui_appearance(
            self.root, {"accent": "xanh-duong", "sidebar": "rail",
                        "radius": "tron"})
        ui_store.reset_ui_appearance(self.root)
        appearance = ui_store.load_ui_appearance(self.root)
        self.assertEqual(appearance["theme"], "system")
        self.assertEqual(appearance["sidebar"], "rail")
        self.assertEqual(appearance["accent"], "tim")
        self.assertEqual(appearance["radius"], "vua")

    def test_reset_nodes_keeps_appearance(self):
        ui_store.set_ui_appearance(self.root, {"bg": "dem-sau"})
        ui_store.reset_ui_prefs(self.root)
        self.assertEqual(ui_store.load_ui_appearance(self.root)["bg"],
                         "dem-sau")


class TestAppearanceHandler(Gd1Fixture):
    def test_set_appearance_valid_and_audit(self):
        cookie, csrf = self.login()
        resp = self.post_prefs(cookie, csrf, {
            "action": "set-appearance", "accent": "xanh-duong",
            "bg": "be-am", "font-size": "lon", "density": "gon",
            "radius": "tron", "next": "/"})
        self.assertEqual(resp.status, 302)
        appearance = ui_store.load_ui_appearance(self.root)
        self.assertEqual(appearance["accent"], "xanh-duong")
        self.assertEqual(appearance["bg"], "be-am")
        audits = [e for e in self.audit_entries()
                  if e["action"] == "ui-prefs-appearance"]
        self.assertEqual(len(audits), 5)

    def test_set_appearance_strange_value_400_no_write(self):
        cookie, csrf = self.login()
        resp = self.post_prefs(cookie, csrf, {
            "action": "set-appearance", "accent": "tim", "bg": "none",
            "font-size": "vua", "density": "thoang", "radius": "meo",
            "next": "/"})
        self.assertEqual(resp.status, 400)
        self.assertFalse(self.prefs_path().exists()
                         and b"meo" in self.prefs_path().read_bytes())
        self.assertEqual(
            ui_store.load_ui_appearance(self.root)["radius"], "vua")

    def test_set_appearance_missing_field_400(self):
        cookie, csrf = self.login()
        resp = self.post_prefs(cookie, csrf, {
            "action": "set-appearance", "accent": "tim", "next": "/"})
        self.assertEqual(resp.status, 400)

    def test_set_sidebar_and_render_rail(self):
        cookie, csrf = self.login()
        resp = self.post_prefs(cookie, csrf, {
            "action": "set-sidebar", "sidebar": "rail",
            "next": "/?tab=chat"})
        self.assertEqual(resp.status, 302)
        self.assertEqual(resp.headers.get("Location"), "/?tab=chat")
        html = self.get("/", cookie).body.decode()
        self.assertIn('data-sidebar="rail"', html)
        self.assertIn('aria-expanded="false"', html)
        self.assertIn('name="sidebar" value="open"', html)
        self.assertIn("Mở rộng thanh điều hướng", html)

    def test_set_sidebar_strange_400(self):
        cookie, csrf = self.login()
        resp = self.post_prefs(cookie, csrf, {
            "action": "set-sidebar", "sidebar": "dong", "next": "/"})
        self.assertEqual(resp.status, 400)

    def test_theme_system_accepted_and_rendered(self):
        cookie, csrf = self.login()
        resp = self.post_prefs(cookie, csrf, {
            "action": "set-theme", "theme": "system", "next": "/"})
        self.assertEqual(resp.status, 302)
        html = self.get("/", cookie).body.decode()
        self.assertIn('data-theme="system"', html)
        # Ca 2 nut segmented deu khong active o che do tu dong.
        self.assertNotIn('theme-toggle-btn is-active', html)

    def test_theme_hades_still_rejected(self):
        cookie, csrf = self.login()
        resp = self.post_prefs(cookie, csrf, {
            "action": "set-theme", "theme": "hades", "next": "/"})
        self.assertEqual(resp.status, 400)

    def test_appearance_attrs_on_html_tag(self):
        cookie, csrf = self.login()
        self.post_prefs(cookie, csrf, {
            "action": "set-appearance", "accent": "hong-dam",
            "bg": "tim-khoi", "font-size": "nho", "density": "gon",
            "radius": "vuong", "next": "/"})
        html = self.get("/", cookie).body.decode()
        for attr in ('data-accent="hong-dam"', 'data-bg="tim-khoi"',
                     'data-font="nho"', 'data-density="gon"',
                     'data-radius="vuong"'):
            self.assertIn(attr, html)
        self.assertNotIn("data-glass", html)

    def test_draft_saved_on_sidebar_toggle(self):
        cookie, csrf = self.login()
        resp = self.post_prefs(cookie, csrf, {
            "action": "set-sidebar", "sidebar": "rail",
            "next": "/?tab=chat&room=chung",
            "draft": "chữ đang gõ dở", "draft_copied": "1",
            "room": "chung"})
        self.assertEqual(resp.status, 302)
        self.assertEqual(self.center.get_draft("chung"),
                         "chữ đang gõ dở")

    def test_draft_not_saved_without_copied_flag(self):
        cookie, csrf = self.login()
        self.center.save_draft("chung", "nháp cũ")
        self.post_prefs(cookie, csrf, {
            "action": "set-theme", "theme": "dark",
            "next": "/?tab=chat&room=chung",
            "draft": "", "draft_copied": "", "room": "chung"})
        self.assertEqual(self.center.get_draft("chung"), "nháp cũ")

    def test_reset_appearance_action(self):
        cookie, csrf = self.login()
        ui_store.set_ui_appearance(self.root, {"accent": "xanh-ngoc"})
        resp = self.post_prefs(cookie, csrf, {
            "action": "reset-appearance", "next": "/settings"})
        self.assertEqual(resp.status, 302)
        self.assertEqual(
            ui_store.load_ui_appearance(self.root)["accent"], "tim")
        audits = [e for e in self.audit_entries()
                  if e["action"] == "ui-prefs-appearance-reset"]
        self.assertEqual(len(audits), 1)


class TestSidebarRender(Gd1Fixture):
    def test_sidebar_groups_and_order(self):
        cookie, _csrf = self.login()
        html = self.get("/", cookie).body.decode()
        for group in ("Điều hành", "Kênh", "Quản trị"):
            self.assertIn('<div class="side-group">%s</div>' % group,
                          html)
        tabs = re.findall(r'data-tab="([^"]+)"', html)
        self.assertEqual(tabs, ["all", "center", "chat", "alerts",
                                "zalo", "telegram"])
        for href in ('href="/accounts"', 'href="/center/files"',
                     'href="/settings"'):
            self.assertIn(href, html)

    def test_bottomnav_six_items(self):
        # (SUA 07/12/2026, phuong an A) Thanh day mobile co 6 muc:
        # them "Toa soan" truoc "Khac" de module co duong vao mobile.
        html = ui_pages.tabs_nav_html("chat", 2, 1, 3, True)
        self.assertIn('class="bottomnav"', html)
        items = re.findall(r'class="bottom-link[^"]*" href="([^"]+)"',
                           html)
        self.assertEqual(items, ["/?tab=all", "/?tab=center",
                                 "/?tab=chat", "/?tab=alerts",
                                 "/toa-soan", "/settings"])
        self.assertIn(">Toà soạn", html)
        self.assertIn(">Khác", html)
        # Dang o trang Toa soan: muc Toa soan sang, "Khac" khong sang.
        html = ui_pages.tabs_nav_html("toa-soan", 0, 0, 0, False)
        self.assertIn('class="bottom-link is-active" href="/toa-soan"',
                      html)
        self.assertNotIn(
            'class="bottom-link is-active" href="/settings"', html)

    def test_sidebar_toggle_button_in_topbar(self):
        cookie, _csrf = self.login()
        html = self.get("/", cookie).body.decode()
        self.assertIn('class="sidebar-toggle prefs-draft-form"', html)
        self.assertIn('name="action" value="set-sidebar"', html)
        self.assertIn('aria-expanded="true"', html)
        self.assertIn("Thu gọn thanh điều hướng", html)
        # next duoc tang response chen de giu dung tab sau POST.
        self.assertIn('name="next" value="/"', html)

    def test_settings_page_has_sidebar(self):
        cookie, _csrf = self.login()
        html = self.get("/settings", cookie).body.decode()
        self.assertIn('aria-label="Điều hướng chính"', html)
        self.assertIn('class="side-link is-active" href="/settings"',
                      html)
        self.assertIn("has-sidebar", html)

    def test_chat_contract_ids_kept(self):
        cookie, _csrf = self.login()
        html = self.get("/", cookie,
                        query={"tab": ["chat"]}).body.decode()
        for element_id in ("center-chat-box", "center-hoi-body",
                           "center-hoi-file", "center-new-pill",
                           "center-scroll-bottom",
                           "center-sender-filter",
                           "center-typing-line"):
            self.assertIn('id="%s"' % element_id, html, element_id)
        self.assertIn('class="center-chat-form"', html)
        self.assertIn("Gửi cho:", html)


class TestAppearanceCss(unittest.TestCase):
    def test_sidebar_width_tokens(self):
        self.assertIn("--sidebar-w: 264px", APP_CSS)
        self.assertIn('html[data-sidebar="rail"] { --sidebar-w: 72px; }',
                      APP_CSS)
        self.assertIn("@media (min-width: 721px) and (max-width: 1099px)",
                      APP_CSS)
        self.assertIn("@media (max-width: 720px)", APP_CSS)

    def test_system_dark_block_matches_hades_tokens(self):
        hades = _tokens(_block(APP_CSS, 'html[data-theme="hades"]'))
        system = _tokens(_block(APP_CSS, 'html[data-theme="system"]'))
        self.assertTrue(hades)
        self.assertEqual(hades, system)

    def test_accent_contrast_both_themes(self):
        root = _tokens(_block(APP_CSS, ":root"))
        hades = dict(root)
        hades.update(_tokens(_block(APP_CSS, 'html[data-theme="hades"]')))
        backgrounds_light = [root["--surface"], root["--surface2"],
                             root["--page"], root["--msg-owner-bg"],
                             root["--msg-account-bg"]]
        backgrounds_dark = [hades["--surface"], hades["--surface2"],
                            hades["--page"], hades["--msg-owner-bg"],
                            hades["--msg-account-bg"]]
        accents = {
            "tim": ("#714cb6", "#38bdf8"),
            "xanh-duong": ("#1d4ed8", "#60a5fa"),
            "xanh-ngoc": ("#115e59", "#2dd4bf"),
            "hong-dam": ("#be185d", "#f472b6"),
        }
        for name, (light_hex, dark_hex) in accents.items():
            for bg in backgrounds_light:
                self.assertGreaterEqual(
                    _contrast(light_hex, bg), 4.5,
                    "%s sang tren %s" % (name, bg))
            for bg in backgrounds_dark:
                self.assertGreaterEqual(
                    _contrast(dark_hex, bg), 4.5,
                    "%s toi tren %s" % (name, bg))
        # Gia tri trong CSS khop bang da do.
        self.assertIn('html[data-accent="xanh-ngoc"] { --accent: #115e59; }',
                      APP_CSS)
        self.assertIn(
            'html[data-theme="hades"][data-accent="hong-dam"] '
            '{ --accent: #f472b6; }', APP_CSS)

    def test_glass_and_scrim_tokens(self):
        self.assertIn("--scrim: rgba(255, 255, 255, 0.6)", APP_CSS)
        # Bộ chọn mức kính đã bỏ 04/12/2026: không còn selector
        # theo mức kính, độ đặc phân lớp cố định.
        self.assertNotIn("data-glass", APP_CSS)
        self.assertIn('url("/static/bg/be-am")', APP_CSS)
        self.assertIn("background: var(--scrim)", APP_CSS)

    def test_font_density_radius_tokens(self):
        self.assertIn('html[data-font="nho"] { --fs-base: 16px; '
                      '--fs-meta: 13px; }', APP_CSS)
        self.assertIn('html[data-font="lon"] { --fs-base: 20px; '
                      '--fs-meta: 15px; }', APP_CSS)
        self.assertIn('html[data-density="gon"]', APP_CSS)
        self.assertIn('html[data-radius="vuong"]', APP_CSS)
        self.assertIn('html[data-radius="tron"]', APP_CSS)
        self.assertIn("font-size: var(--fs-base)", APP_CSS)

    def test_no_inline_style_or_handler(self):
        html = ui_pages.layout("Test", "<p>x</p>",
                               csrf_token="TEST-FAKE-CSRF")
        self.assertNotIn('style="', html)
        self.assertIsNone(re.search(r"\son(click|submit|change)=", html))


class TestBgRoute(Gd1Fixture):
    def test_bg_preset_served(self):
        resp = self.app.handle(self.request("GET", "/static/bg/be-am"))
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.headers.get("Content-Type"), "image/webp")
        self.assertEqual(resp.body[:4], b"RIFF")
        self.assertLessEqual(len(resp.body), 200 * 1024)

    def test_bg_unknown_preset_404(self):
        resp = self.app.handle(self.request("GET", "/static/bg/la"))
        self.assertEqual(resp.status, 404)
        resp = self.app.handle(
            self.request("GET", "/static/bg/../ui_prefs.json"))
        self.assertEqual(resp.status, 404)

    def test_bg_images_are_webp_under_limit(self):
        self.assertEqual(sorted(BG_IMAGES_B64),
                         ["be-am", "dem-sau", "tim-khoi", "xanh-suong"])
        for name, encoded in BG_IMAGES_B64.items():
            data = base64.b64decode(encoded)
            self.assertEqual(data[:4], b"RIFF", name)
            self.assertEqual(data[8:12], b"WEBP", name)
            self.assertLessEqual(len(data), 200 * 1024, name)


if __name__ == "__main__":
    unittest.main()
