#!/usr/bin/env python3
"""Test GĐ4 giao diện toàn bộ 03/12/2026 — Tài khoản + Cài đặt chung.

Phạm vi: thẻ tài khoản MuseHub với avatar chữ cái, giữ nguyên mức
báo lỗi vận hành 3 mức và mọi form/quyền hiện có; Cài đặt chung
theo hệ thẻ, mục Cài đặt giao diện đầy đủ dùng hạ tầng GĐ1 (theme
Sáng/Tối/Tự động, 4 màu nhấn, 5 nền, 3 cỡ chữ, 2 độ gọn, 3 bo
góc, 3 mức kính, đặt lại mặc định), lưu qua POST /api/ui-prefs
giữ đúng trang bằng trường next, giá trị lạ bị từ chối toàn bộ;
nhóm File giữ thư mục lưu + thư mục sao lưu; CSP nghiêm, vùng bấm
>= 40px, tương phản >= 4,5:1, cấu trúc mobile 390px không tràn.

unittest, stdlib-only. Mật khẩu/token trong test là mẫu giả rõ ràng.
"""

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlencode

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from pc.ui import ui_app, ui_auth, ui_pages, ui_store  # noqa: E402
from pc.ui.ui_static import APP_CSS  # noqa: E402

PASSWORD = "mat-khau-gia-gd4-03-12"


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


def _accounts():
    return {"accounts": {
        "muse-chinh": {
            "display_name": "Muse chính", "notes": "Tài khoản chính",
            "chat_color": "#7c3aed"},
        "muse-phu": {
            "display_name": "Muse phụ", "notes": "",
            "chat_color": "#16a34a"},
        "muse-ngoai": {
            "display_name": "Muse ngoài", "notes": "",
            "chat_color": "#c2410c"},
    }}


def _center_info():
    return {
        "muse-chinh": {
            "participating": True, "secret_has": True,
            "secret_issued_text": "01/12/2026",
            "discussion_enabled": True, "chat_color": "#7c3aed",
            "alert_level": "all"},
        "muse-phu": {
            "participating": False, "secret_has": True,
            "secret_issued_text": "02/12/2026",
            "discussion_enabled": False, "chat_color": "#16a34a",
            "alert_level": "off"},
        "muse-ngoai": {
            "participating": False, "secret_has": False,
            "secret_issued_text": None,
            "discussion_enabled": True, "chat_color": "#c2410c",
            "alert_level": "serious"},
    }


class Gd4Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "config").mkdir()
        (self.root / "secrets").mkdir()
        (self.root / "data" / "bot-a").mkdir(parents=True)
        (self.root / "data" / "bot-b").mkdir(parents=True)
        (self.root / "ui-config").mkdir()
        (self.root / "registry.json").write_text(json.dumps({
            "version": 1,
            "bots": {
                "bot-a": {
                    "bot_id": "bot-a", "platform": "zalo",
                    "display_name": "Bot A", "enabled": True,
                    "paused": False, "awaiting_muse_sync": False,
                    "token_pending_verification": False,
                    "owner_account": "muse-chinh"},
                "bot-b": {
                    "bot_id": "bot-b", "platform": "telegram",
                    "display_name": "Bot B", "enabled": True,
                    "paused": False, "awaiting_muse_sync": False,
                    "token_pending_verification": False,
                    "owner_account": None},
            }}), encoding="utf-8")
        (self.root / "ui-config" / "accounts.json").write_text(
            json.dumps({"version": 1, "accounts": {
                "muse-chinh": {
                    "display_name": "Muse chính",
                    "center_participating": True,
                    "center_discussion_enabled": True,
                    "center_alert_level": "all",
                    "chat_color": "#7c3aed"},
                "muse-phu": {
                    "display_name": "Muse phụ",
                    "center_participating": False,
                    "center_discussion_enabled": False,
                    "center_alert_level": "off",
                    "chat_color": "#16a34a"},
                "muse-ngoai": {
                    "display_name": "Muse ngoài",
                    "center_participating": False,
                    "center_alert_level": "gia-tri-la",
                    "chat_color": "#c2410c"},
            }}), encoding="utf-8")
        for account_id in ("muse-chinh", "muse-phu"):
            for kind in ("fetch", "push"):
                (self.root / "secrets" /
                 ("center-%s.%s_secret" % (account_id, kind))).write_text(
                    "TEST-FAKE-SECRET-%s-%s\n" % (account_id, kind),
                    encoding="utf-8")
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

    def post(self, path, session_cookie, csrf_token, form):
        payload = dict(form)
        payload["csrf_token"] = csrf_token
        return self.app.handle(self.request(
            "POST", path, form=payload,
            headers={"Cookie": session_cookie}))


class TestAppearanceStoreGd4(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "ui-config").mkdir()

    def test_settings_round_trip_preserves_other_prefs(self):
        path = self.root / "ui-config" / "ui_prefs.json"
        path.write_text(json.dumps({
            "version": 1, "collapsed": {"activity": True},
            "theme": "dark", "sidebar": "rail",
            "shared-links-state": "open", "khoa-la": 123}),
            encoding="utf-8")
        old, new, old_theme, new_theme = \
            ui_store.set_ui_appearance_settings(self.root, {
                "accent": "hong-dam", "bg": "dem-sau",
                "font-size": "lon", "density": "gon",
                "radius": "tron", "glass": "nhe"}, "system")
        self.assertEqual((old_theme, new_theme), ("dark", "system"))
        self.assertEqual(old["accent"], "tim")
        self.assertEqual(new["accent"], "hong-dam")
        appearance = ui_store.load_ui_appearance(self.root)
        self.assertEqual(appearance["theme"], "system")
        self.assertEqual(appearance["sidebar"], "rail")
        self.assertEqual(appearance["glass"], "nhe")
        self.assertTrue(ui_store.load_ui_prefs(self.root)["activity"])
        stored = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(stored["shared-links-state"], "open")
        self.assertEqual(stored["khoa-la"], 123)

    def test_settings_invalid_rejected_without_write(self):
        ui_store.set_ui_appearance_settings(self.root, {
            "accent": "xanh-ngoc", "bg": "be-am", "font-size": "nho",
            "density": "gon", "radius": "vuong", "glass": "dac"},
            "dark")
        path = self.root / "ui-config" / "ui_prefs.json"
        before = path.read_bytes()
        valid = {
            "accent": "tim", "bg": "none", "font-size": "vua",
            "density": "thoang", "radius": "vua", "glass": "vua"}
        with self.assertRaises(ValueError):
            ui_store.set_ui_appearance_settings(
                self.root, valid, "hades")
        bad_value = dict(valid, glass="sieu-mo")
        with self.assertRaises(ValueError):
            ui_store.set_ui_appearance_settings(
                self.root, bad_value, "light")
        missing = dict(valid)
        del missing["bg"]
        with self.assertRaises(ValueError):
            ui_store.set_ui_appearance_settings(
                self.root, missing, "light")
        extra = dict(valid, sidebar="rail")
        with self.assertRaises(ValueError):
            ui_store.set_ui_appearance_settings(
                self.root, extra, "light")
        self.assertEqual(path.read_bytes(), before)

    def test_load_settings_defaults_and_fallback(self):
        collapsed, theme, appearance = \
            ui_store.load_ui_prefs_settings(self.root)
        self.assertEqual(theme, "light")
        self.assertEqual(appearance["accent"], "tim")
        self.assertIn("activity", collapsed)
        path = self.root / "ui-config" / "ui_prefs.json"
        path.write_text(json.dumps({
            "version": 1, "collapsed": {}, "theme": "system",
            "accent": "khong-co", "radius": "tron"}),
            encoding="utf-8")
        _collapsed, theme, appearance = \
            ui_store.load_ui_prefs_settings(self.root)
        self.assertEqual(theme, "system")
        self.assertEqual(appearance["accent"], "tim")
        self.assertEqual(appearance["radius"], "tron")

    def test_alert_level_preserved_by_account_rewrite(self):
        path = self.root / "ui-config" / "accounts.json"
        path.write_text(json.dumps({"version": 1, "accounts": {
            "muse-chinh": {
                "display_name": "Muse chính",
                "center_alert_level": "all"},
            "muse-phu": {
                "display_name": "Muse phụ",
                "center_alert_level": "off"},
            "muse-ngoai": {
                "display_name": "Muse ngoài",
                "center_alert_level": "gia-tri-la"},
        }}), encoding="utf-8")
        accounts = ui_store.read_accounts(self.root)["accounts"]
        self.assertEqual(accounts["muse-chinh"]["center_alert_level"],
                         "all")
        self.assertEqual(accounts["muse-phu"]["center_alert_level"],
                         "off")
        self.assertEqual(accounts["muse-ngoai"]["center_alert_level"],
                         "serious")
        ui_store.modify_accounts(
            self.root, lambda data: data["accounts"]["muse-phu"].update(
                {"display_name": "Muse phụ đổi tên"}))
        stored = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(
            stored["accounts"]["muse-chinh"]["center_alert_level"],
            "all")
        self.assertEqual(
            stored["accounts"]["muse-phu"]["center_alert_level"],
            "off")


class TestAppearanceHandlerGd4(Gd4Fixture):
    def _appearance_form(self, **overrides):
        form = {
            "action": "set-appearance", "theme": "system",
            "accent": "hong-dam", "bg": "dem-sau",
            "font-size": "lon", "density": "gon",
            "radius": "tron", "glass": "nhe",
            "next": "/settings#nhom-giao-dien"}
        form.update(overrides)
        return form

    def test_full_save_redirect_audit_and_checked(self):
        cookie, csrf = self.login()
        resp = self.post("/api/ui-prefs", cookie, csrf,
                         self._appearance_form())
        self.assertEqual(resp.status, 302)
        self.assertEqual(resp.headers.get("Location"),
                         "/settings#nhom-giao-dien")
        appearance = ui_store.load_ui_appearance(self.root)
        self.assertEqual(appearance["theme"], "system")
        self.assertEqual(appearance["accent"], "hong-dam")
        self.assertEqual(appearance["bg"], "dem-sau")
        self.assertEqual(appearance["font-size"], "lon")
        self.assertEqual(appearance["density"], "gon")
        self.assertEqual(appearance["radius"], "tron")
        self.assertEqual(appearance["glass"], "nhe")
        audits = self.audit_entries()
        self.assertEqual(
            len([e for e in audits
                 if e["action"] == "ui-prefs-theme"]), 1)
        self.assertEqual(
            len([e for e in audits
                 if e["action"] == "ui-prefs-appearance"]), 6)
        html = self.get("/settings", cookie).body.decode()
        self.assertIn('name="theme" value="system" checked', html)
        self.assertIn('name="accent" value="hong-dam" checked', html)
        self.assertIn('data-theme="system"', html)
        self.assertIn('data-accent="hong-dam"', html)

    def test_invalid_theme_rejects_whole_save(self):
        cookie, csrf = self.login()
        self.post("/api/ui-prefs", cookie, csrf,
                  self._appearance_form(theme="dark", accent="tim"))
        before = self.prefs_path().read_bytes()
        resp = self.post(
            "/api/ui-prefs", cookie, csrf,
            self._appearance_form(theme="hades", accent="xanh-ngoc"))
        self.assertEqual(resp.status, 400)
        self.assertEqual(self.prefs_path().read_bytes(), before)
        self.assertEqual(
            ui_store.load_ui_appearance(self.root)["accent"], "tim")

    def test_invalid_appearance_does_not_write_theme(self):
        cookie, csrf = self.login()
        resp = self.post(
            "/api/ui-prefs", cookie, csrf,
            self._appearance_form(theme="dark", glass="sieu-mo"))
        self.assertEqual(resp.status, 400)
        appearance = ui_store.load_ui_appearance(self.root)
        self.assertEqual(appearance["theme"], "light")
        self.assertEqual(appearance["glass"], "vua")

    def test_old_client_without_theme_still_works(self):
        cookie, csrf = self.login()
        form = self._appearance_form()
        del form["theme"]
        resp = self.post("/api/ui-prefs", cookie, csrf, form)
        self.assertEqual(resp.status, 302)
        appearance = ui_store.load_ui_appearance(self.root)
        self.assertEqual(appearance["theme"], "light")
        self.assertEqual(appearance["accent"], "hong-dam")

    def test_reset_appearance_keeps_theme_and_sidebar(self):
        cookie, csrf = self.login()
        ui_store.set_ui_sidebar(self.root, "rail")
        self.post("/api/ui-prefs", cookie, csrf,
                  self._appearance_form())
        resp = self.post("/api/ui-prefs", cookie, csrf, {
            "action": "reset-appearance",
            "next": "/settings#nhom-giao-dien"})
        self.assertEqual(resp.status, 302)
        self.assertEqual(resp.headers.get("Location"),
                         "/settings#nhom-giao-dien")
        appearance = ui_store.load_ui_appearance(self.root)
        self.assertEqual(appearance["theme"], "system")
        self.assertEqual(appearance["sidebar"], "rail")
        self.assertEqual(appearance["accent"], "tim")
        self.assertEqual(appearance["bg"], "none")
        self.assertEqual(appearance["radius"], "vua")


class TestSettingsPageGd4(unittest.TestCase):
    def _html(self, **overrides):
        kwargs = {
            "center_config": {
                "file_store_dir": "/tmp/gd4-files",
                "backup_dir": "/tmp/gd4-backups"},
            "theme": "system",
            "appearance": {
                "accent": "hong-dam", "bg": "dem-sau",
                "font-size": "lon", "density": "gon",
                "radius": "tron", "glass": "nhe", "sidebar": "rail"}}
        kwargs.update(overrides)
        return ui_pages.ui_settings_page_html({}, "tok", **kwargs)

    def test_full_appearance_form_and_file_group(self):
        html = self._html()
        self.assertIn('class="gd4-page gd4-settings-page"', html)
        self.assertEqual(html.count('class="settings-card '), 7)
        self.assertIn("<h3>Cài đặt giao diện</h3>", html)
        self.assertEqual(html.count('value="set-appearance"'), 1)
        self.assertEqual(html.count('value="reset-appearance"'), 1)
        self.assertGreaterEqual(
            html.count('value="/settings#nhom-giao-dien"'), 2)
        for name, values in (
                ("theme", ("light", "dark", "system")),
                ("accent", ("tim", "xanh-duong", "xanh-ngoc",
                            "hong-dam")),
                ("bg", ("none", "be-am", "xanh-suong", "dem-sau",
                        "tim-khoi")),
                ("font-size", ("nho", "vua", "lon")),
                ("density", ("thoang", "gon")),
                ("radius", ("vuong", "vua", "tron")),
                ("glass", ("dac", "vua", "nhe"))):
            for value in values:
                self.assertIn('name="%s" value="%s"' % (name, value),
                              html, (name, value))
        for checked in (
                'name="theme" value="system" checked',
                'name="accent" value="hong-dam" checked',
                'name="bg" value="dem-sau" checked',
                'name="font-size" value="lon" checked',
                'name="density" value="gon" checked',
                'name="radius" value="tron" checked',
                'name="glass" value="nhe" checked'):
            self.assertIn(checked, html)
        self.assertIn("Lưu giao diện", html)
        self.assertIn("Về mặc định giao diện", html)
        self.assertIn('name="file_store_dir" value="/tmp/gd4-files"',
                      html)
        self.assertIn('name="backup_dir" value="/tmp/gd4-backups"',
                      html)
        self.assertIn("Lưu thư mục lưu file", html)
        self.assertIn("Lưu thư mục sao lưu", html)
        self.assertIn('value="reset-defaults"', html)
        self.assertNotIn('style="', html)
        self.assertIsNone(re.search(r"\son(click|submit|change)=", html))

    def test_group_order_and_anchors_kept(self):
        html = self._html()
        headings = ["1. Dọn dẹp", "2. File", "3. Việc quá hạn",
                    "4. Cảnh báo", "5. Giao diện", "6. Đồng bộ",
                    "7. Link chung"]
        positions = [html.index(h) for h in headings]
        self.assertEqual(positions, sorted(positions))
        for anchor in ("nhom-don-dep", "nhom-file", "nhom-qua-han",
                       "nhom-canh-bao", "nhom-giao-dien",
                       "nhom-dong-bo", "nhom-link-chung"):
            self.assertIn('id="%s"' % anchor, html)
            self.assertIn('href="#%s"' % anchor, html)
        self.assertLess(html.index("Cài đặt giao diện"),
                        html.index("<table>"))

    def test_invalid_appearance_falls_back_to_defaults(self):
        html = self._html(theme="gia-tri-la", appearance={
            "accent": "cam", "bg": "anh-la", "font-size": "sieu-lon",
            "density": "chat", "radius": "meo", "glass": "trong"})
        for checked in (
                'name="theme" value="light" checked',
                'name="accent" value="tim" checked',
                'name="bg" value="none" checked',
                'name="font-size" value="vua" checked',
                'name="density" value="thoang" checked',
                'name="radius" value="vua" checked',
                'name="glass" value="vua" checked'):
            self.assertIn(checked, html)


class TestAccountsPageGd4(unittest.TestCase):
    def _html(self):
        return ui_pages.accounts_page_html(
            _accounts(),
            {"muse-chinh": ["bot-a"], "muse-phu": [],
             "muse-ngoai": [], None: ["bot-b"]},
            {"bot-a": "Bot A", "bot-b": "Bot B"}, "tok",
            center_info=_center_info())

    def test_cards_avatar_and_bot_links(self):
        html = self._html()
        self.assertIn('class="gd4-page gd4-accounts-page"', html)
        self.assertEqual(html.count("account-manage-card"), 4)
        self.assertEqual(html.count("avatar avatar--account"), 3)
        self.assertIn('data-account-id="muse-chinh"', html)
        self.assertIn('data-center-state="participating"', html)
        self.assertIn('data-color="#7c3aed"', html)
        self.assertIn('data-color="#16a34a"', html)
        self.assertIn("avatar--ink-dark", html)
        self.assertIn("Tài khoản chính", html)
        self.assertIn('class="bot-link" href="/bots/bot-a"', html)
        self.assertIn('class="bot-link" href="/bots/bot-b"', html)
        self.assertIn("Chưa gắn tài khoản", html)
        self.assertNotIn('style="', html)
        self.assertIsNone(re.search(r"\son(click|submit|change)=", html))

    def test_center_forms_and_alert_levels_preserved(self):
        html = self._html()
        self.assertEqual(html.count('data-alert-level="'), 3)
        self.assertIn('data-alert-level="all"', html)
        self.assertIn('data-alert-level="off"', html)
        self.assertIn('data-alert-level="serious"', html)
        for value, label in (
                ("serious", "Chỉ cảnh báo nghiêm trọng"),
                ("all", "Mọi cảnh báo"),
                ("off", "Tắt hẳn tin nhắn báo lỗi")):
            self.assertEqual(
                html.count('value="%s"' % value), 3, value)
            self.assertIn(label, html)
        self.assertIn('value="all" selected', html)
        self.assertIn('value="off" selected', html)
        self.assertIn('value="serious" selected', html)
        self.assertIn(
            'action="/accounts/muse-chinh/center/alert-level"', html)
        self.assertIn(
            'action="/accounts/muse-chinh/center/discussion"', html)
        self.assertIn('name="enabled" value="0"', html)
        self.assertIn('name="enabled" value="1"', html)
        self.assertIn(
            'action="/accounts/muse-chinh/center/pause"', html)
        self.assertIn('href="/accounts/muse-chinh/center/remove"',
                      html)
        self.assertIn(
            'action="/accounts/muse-phu/center/resume"', html)
        self.assertIn('href="/accounts/muse-phu/center/join"', html)
        self.assertIn('href="/accounts/muse-ngoai/center/join"', html)
        self.assertNotIn(
            'action="/accounts/muse-ngoai/center/resume"', html)
        self.assertIn('action="/accounts/muse-chinh/rename"', html)
        self.assertIn('id="rename-muse-chinh"', html)
        self.assertIn('action="/accounts/muse-chinh/delete"', html)
        self.assertIn("Gỡ tài khoản", html)

    def test_invalid_avatar_color_falls_back(self):
        accounts = {"accounts": {"muse-la": {
            "display_name": "Muse lạ", "chat_color": "red"}}}
        info = {"muse-la": {
            "participating": False, "secret_has": False,
            "discussion_enabled": True, "chat_color": "bad",
            "alert_level": "serious"}}
        html = ui_pages.accounts_page_html(
            accounts, {"muse-la": []}, {}, "tok", center_info=info)
        self.assertIn('data-color="#475569"', html)
        self.assertIn("avatar--ink-light", html)
        self.assertGreaterEqual(_contrast("#ffffff", "#475569"), 4.5)


class TestAccountsHandlerGd4(Gd4Fixture):
    def test_accounts_page_alert_levels_and_rename_preserves(self):
        cookie, csrf = self.login()
        html = self.get("/accounts", cookie).body.decode()
        self.assertIn('data-alert-level="all"', html)
        self.assertIn('data-alert-level="off"', html)
        self.assertIn('data-alert-level="serious"', html)
        self.assertIn('value="all" selected', html)
        self.assertIn('value="off" selected', html)
        resp = self.post(
            "/accounts/muse-chinh/center/alert-level", cookie, csrf,
            {"level": "off"})
        self.assertEqual(resp.status, 302)
        accounts = ui_store.read_accounts(self.root)["accounts"]
        self.assertEqual(
            accounts["muse-chinh"]["center_alert_level"], "off")
        resp = self.post(
            "/accounts/muse-phu/rename", cookie, csrf,
            {"display_name": "Muse phụ mới"})
        self.assertEqual(resp.status, 302)
        accounts = ui_store.read_accounts(self.root)["accounts"]
        self.assertEqual(
            accounts["muse-phu"]["center_alert_level"], "off")
        self.assertEqual(
            accounts["muse-chinh"]["center_alert_level"], "off")
        html = self.get("/accounts", cookie).body.decode()
        self.assertIn("Muse phụ mới", html)
        self.assertEqual(html.count('value="off" selected'), 2)


class TestGd4Css(unittest.TestCase):
    def test_tokens_solid_surfaces_and_glass_scope(self):
        self.assertIn(".account-manage-card {", APP_CSS)
        self.assertIn("background: var(--surface2);", APP_CSS)
        self.assertIn(".settings-card {", APP_CSS)
        self.assertIn("background: var(--surface);", APP_CSS)
        self.assertIn("border-radius: var(--radius-lg)", APP_CSS)
        self.assertIn("padding: var(--pad-card)", APP_CSS)
        self.assertIn("box-shadow: var(--shadow-soft)", APP_CSS)
        self.assertIn("background: var(--glass-bg)", APP_CSS)
        self.assertIn("backdrop-filter: blur(var(--glass-blur))",
                      APP_CSS)
        self.assertIn(".appearance-option:has(> input:checked)",
                      APP_CSS)
        self.assertIn("background: var(--secondary-bg)", APP_CSS)
        self.assertIn('url("/static/bg/dem-sau")', APP_CSS)

    def test_tap_targets_and_mobile_structure(self):
        self.assertIn(".bot-link {", APP_CSS)
        self.assertIn("min-height: 44px;", APP_CSS)
        self.assertIn("min-height: 52px;", APP_CSS)
        self.assertIn("min-height: 48px;", APP_CSS)
        self.assertIn("grid-template-columns: repeat(2, minmax(0, 1fr))",
                      APP_CSS)
        self.assertIn("grid-template-columns: 1fr;", APP_CSS)
        self.assertIn("overflow-x: auto;", APP_CSS)
        self.assertIn("min-width: 0;", APP_CSS)
        self.assertIn("overflow-wrap: anywhere;", APP_CSS)

    def test_contrast_solid_surfaces_and_avatars(self):
        light_surfaces = ("#ffffff", "#faf9f6", "#ede7f6")
        dark_surfaces = ("#0d1530", "#111a38", "#12204a")
        for surface in light_surfaces:
            self.assertGreaterEqual(_contrast("#292827", surface), 4.5)
            self.assertGreaterEqual(_contrast("#5f6368", surface), 4.5)
        for surface in dark_surfaces:
            self.assertGreaterEqual(_contrast("#dbe7ff", surface), 4.5)
            self.assertGreaterEqual(_contrast("#7f93c4", surface), 4.5)
        for color in ("#57534e", "#7c3aed", "#16a34a", "#c2410c",
                      "#be185d", "#475569"):
            ink = "#0b1220" if ui_pages._avatar_ink_class(color) \
                == "avatar--ink-dark" else "#ffffff"
            self.assertGreaterEqual(_contrast(ink, color), 4.5, color)


if __name__ == "__main__":
    unittest.main()
