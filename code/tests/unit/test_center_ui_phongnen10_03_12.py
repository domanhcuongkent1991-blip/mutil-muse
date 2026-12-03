#!/usr/bin/env python3
"""Test bộ 10 ảnh phông nền có sẵn (chuyến 03/12/2026).

Phạm vi:
1. Bảng 10 nền ảnh đóng (mã -> file .webp + tên tiếng Việt) trong
   ``UI_APPEARANCE_VALUES["bg"]``; file ảnh trong ``pc/ui/bg_presets``
   khớp mã băm chuẩn của ảnh chủ nhân cung cấp (file nhị phân chuyển
   riêng kèm chuyến áp PC, kiểm mã băm trước khi đặt).
2. Phục vụ qua /static/bg/<mã> cùng nguồn (CSP img-src 'self' giữ
   nguyên), mã lạ/thiếu file -> 404; thiếu file thì đọc giao diện
   về "none" và lưu lựa chọn bị từ chối 400.
3. Trang Cài đặt giao diện: thư viện 10 ảnh thu nhỏ + tên để bấm
   chọn, ảnh thiếu file bị khóa kèm ghi chú; vẫn giữ tải ảnh tự
   chọn, độ nổi phông nền bg-overlay và bỏ nền ("none").
4. CSS: mỗi nền ảnh có quy tắc body::before + lớp phủ theo
   bg-overlay (alpha phủ = 100 − độ nổi); tương phản chữ chính
   trên lớp phủ alpha 0.75 (ảnh xấu nhất đen/trắng) đạt
   >= 4,5:1 cả 2 theme; bề mặt chứa chữ vẫn đặc.

unittest, stdlib-only. Mật khẩu trong test là mẫu giả rõ ràng.
"""

import hashlib
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlencode

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from pc.center import center_store  # noqa: E402
from pc.ui import ui_app, ui_auth, ui_pages, ui_store  # noqa: E402
from pc.ui.ui_static import APP_CSS  # noqa: E402

PASSWORD = "mat-khau-test-gia-phongnen10"

EXPECTED_SHA256 = {
    "vu-tru":
        "02e3da5a4872743b907e28588b4466c6eec1a3a1880d2de882786d129c9a92d1",
    "thien-nhien":
        "a29227861a01106a94d5ffaec4f9ab59e8811d5ab33946dfeb21650986042ee4",
    "anime":
        "55e6ed7c0229b7021b8b4c494e020649f99d709c36c6882b14c83f09b15ba814",
    "thanh-pho-tuong-lai":
        "14471b8324129ea2cff0992c62965fcb1066e4787a18bdf1836e717a7a0a08d3",
    "bien-dao":
        "0ea0dee8fe26318159ddc8d8e208c158303712f46365860d21b9ae9200e8f2c8",
    "nui-tuyet-1":
        "910ac5e279c6e523733e46a04a98cbd6f055a6e62123716f3ff48a3326079f9a",
    "nui-tuyet-2":
        "f70912930e36c00d92365fc6a36a3fa07d0c308ed7b523fd85aba1ddb55a699c",
    "hoa-anh-dao-1":
        "eba8130e5016df0280e50527806997c3c3f6e01247dbe96756e3f0d7a30d9dea",
    "hoa-anh-dao-2":
        "b7bca30e8a3a7dcd9ecf88aa5efc760fe89eb138f3d1df7cad0aefcdec638ba8",
    "sa-mac":
        "8ff673d6797bd815176ef1f4d5d28c81cf965d4214cca45e3f7c1d50c4cf4f3e",
}


def _tokens(block):
    return dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*([^;]+);", block))


def _block(css, selector):
    match = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
    return match.group(1) if match else ""


def _hex_rgb(value):
    value = value.strip().lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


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


def _composite(overlay_rgb, alpha, photo_rgb):
    return tuple(round(alpha * o + (1 - alpha) * p)
                 for o, p in zip(overlay_rgb, photo_rgb))


class PhongNen10Fixture(unittest.TestCase):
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

    def request(self, method, path, form=None, headers=None, query=None,
                body=None, content_type=None):
        hdrs = dict(headers or {})
        payload = body if body is not None else b""
        if form is not None:
            payload = urlencode(form).encode("utf-8")
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        if content_type:
            hdrs["Content-Type"] = content_type
        return ui_app.Request(method, path, query=query or {},
                              headers=hdrs, body=payload,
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

    def get(self, path, session_cookie=None, query=None):
        headers = {"Cookie": session_cookie} if session_cookie else {}
        return self.app.handle(self.request(
            "GET", path, headers=headers, query=query or {}))

    def post_appearance(self, session_cookie, csrf_token, bg,
                        overlay="50"):
        form = {
            "csrf_token": csrf_token, "action": "set-appearance",
            "next": "/settings#nhom-giao-dien", "theme": "light",
            "accent": "tim", "bg": bg, "bg-overlay": overlay,
            "font-size": "vua", "font-family": "mac-dinh",
            "font-weight": "thuong", "line-height": "vua",
            "density": "thoang", "radius": "vua", "glass": "vua",
        }
        return self.app.handle(self.request(
            "POST", "/api/ui-prefs", form=form,
            headers={"Cookie": session_cookie}))


class TestPhotoBgStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "ui-config").mkdir()

    def test_ten_presets_in_closed_table(self):
        self.assertEqual(len(ui_store.PHOTO_BG_PRESETS), 10)
        for preset_id in ui_store.PHOTO_BG_PRESETS:
            self.assertIn(preset_id, ui_store.UI_APPEARANCE_VALUES["bg"])
        # Nen cu giu nguyen (lua chon da luu khong vo).
        for old in ("none", "be-am", "xanh-suong", "dem-sau",
                    "tim-khoi", "custom"):
            self.assertIn(old, ui_store.UI_APPEARANCE_VALUES["bg"])
        self.assertEqual(ui_store.UI_APPEARANCE_DEFAULTS["bg"], "none")

    def test_preset_files_match_expected_hashes(self):
        for preset_id, expected in EXPECTED_SHA256.items():
            path = ui_store.photo_bg_path(preset_id)
            self.assertIsNotNone(path, preset_id)
            self.assertTrue(path.exists(), preset_id)
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertEqual(digest, expected, preset_id)
            self.assertTrue(ui_store.has_photo_bg(preset_id), preset_id)
            data, content_type = ui_store.load_photo_bg(preset_id)
            self.assertEqual(content_type, "image/webp", preset_id)
            self.assertEqual(
                hashlib.sha256(data).hexdigest(), expected, preset_id)
        self.assertEqual(ui_store.available_photo_bgs(),
                         tuple(ui_store.PHOTO_BG_PRESETS))

    def test_unknown_and_traversal_ids_rejected(self):
        for bad in ("khong-co", "../ui_store", "..%2fsecret", "",
                    "vu-tru.webp", "VU-TRU"):
            self.assertIsNone(ui_store.photo_bg_path(bad), bad)
            self.assertFalse(ui_store.has_photo_bg(bad), bad)
            self.assertIsNone(ui_store.load_photo_bg(bad), bad)

    def test_missing_file_falls_back_to_none(self):
        ui_store.set_ui_appearance(self.root, {"bg": "vu-tru"})
        self.assertEqual(
            ui_store.load_ui_appearance(self.root)["bg"], "vu-tru")
        empty_dir = Path(self.tmp.name) / "bg-trong"
        empty_dir.mkdir()
        old_dir = ui_store.PHOTO_BG_DIR
        ui_store.PHOTO_BG_DIR = empty_dir
        try:
            self.assertFalse(ui_store.has_photo_bg("vu-tru"))
            self.assertEqual(ui_store.available_photo_bgs(), ())
            self.assertEqual(
                ui_store.load_ui_appearance(self.root)["bg"], "none")
        finally:
            ui_store.PHOTO_BG_DIR = old_dir
        # File co lai thi lua chon da luu hien lai (khong bi ghi de).
        self.assertEqual(
            ui_store.load_ui_appearance(self.root)["bg"], "vu-tru")


class TestPhotoBgHandler(PhongNen10Fixture):
    def test_preset_route_serves_webp_same_origin(self):
        for preset_id, expected in EXPECTED_SHA256.items():
            resp = self.get("/static/bg/" + preset_id)
            self.assertEqual(resp.status, 200, preset_id)
            self.assertEqual(resp.headers.get("Content-Type"),
                             "image/webp", preset_id)
            self.assertEqual(
                hashlib.sha256(resp.body).hexdigest(), expected,
                preset_id)
            csp = resp.headers.get("Content-Security-Policy", "")
            self.assertIn("img-src 'self'", csp, preset_id)
            self.assertNotIn("unsafe-inline", csp, preset_id)

    def test_preset_route_unknown_404(self):
        for path in ("/static/bg/khong-co", "/static/bg/..%2fui_store",
                     "/static/bg/vu-tru.webp"):
            resp = self.get(path)
            self.assertEqual(resp.status, 404, path)

    def test_select_photo_bg_saves_and_applies(self):
        cookie, csrf = self.login()
        resp = self.post_appearance(cookie, csrf, "hoa-anh-dao-1",
                                    overlay="75")
        self.assertEqual(resp.status, 302, resp.body[:200])
        appearance = ui_store.load_ui_appearance(self.root)
        self.assertEqual(appearance["bg"], "hoa-anh-dao-1")
        self.assertEqual(appearance["bg-overlay"], "75")
        for path in ("/", "/settings"):
            html = self.get(path, cookie).body.decode()
            self.assertIn('data-bg="hoa-anh-dao-1"', html, path)
            self.assertIn('data-bg-overlay="75"', html, path)
        # Bo nen: chon "none" quay ve nen thuong.
        resp = self.post_appearance(cookie, csrf, "none")
        self.assertEqual(resp.status, 302, resp.body[:200])
        self.assertEqual(
            ui_store.load_ui_appearance(self.root)["bg"], "none")

    def test_select_missing_photo_bg_400_no_write(self):
        cookie, csrf = self.login()
        empty_dir = Path(self.tmp.name) / "bg-trong"
        empty_dir.mkdir()
        old_dir = ui_store.PHOTO_BG_DIR
        ui_store.PHOTO_BG_DIR = empty_dir
        try:
            resp = self.post_appearance(cookie, csrf, "vu-tru")
            self.assertEqual(resp.status, 400)
            resp = self.get("/static/bg/vu-tru")
            self.assertEqual(resp.status, 404)
        finally:
            ui_store.PHOTO_BG_DIR = old_dir
        self.assertEqual(
            ui_store.load_ui_appearance(self.root)["bg"], "none")

    def test_settings_gallery_lists_ten_thumbnails(self):
        cookie, _csrf = self.login()
        html = self.get("/settings", cookie).body.decode()
        for preset_id, (_filename, label) in \
                ui_store.PHOTO_BG_PRESETS.items():
            self.assertIn(label, html, preset_id)
            self.assertIn(
                'name="bg" value="%s"' % preset_id, html, preset_id)
            self.assertIn("appearance-bg-thumb--%s" % preset_id,
                          html, preset_id)
        # Giu chuc nang cu: tai anh tu chon + bo nen; do noi
        # phong nen la thanh truot 0-100% (sua 22:47, chot chieu
        # 23:22 03/12/2026: 100% nen hien ro nhat).
        self.assertIn('name="bg" value="none"', html)
        self.assertIn("Tải ảnh nền lên", html)
        self.assertIn('<input type="range" id="bg-overlay" '
                      'name="bg-overlay" min="0" max="100" '
                      'step="1" value="50">', html)
        self.assertIn("Độ nổi phông nền", html)
        self.assertIn("100% (nền hiện rõ nhất)", html)
        # The nen gon (sua 22:44): luoi + the rieng cho muc Nen.
        self.assertIn("appearance-options--bg", html)
        self.assertIn("appearance-option--bg", html)

    def test_settings_missing_photo_disabled_with_note(self):
        html = ui_pages.ui_settings_page_html(
            {}, "csrf-test", appearance={"bg": "vu-tru"},
            photo_bgs=("bien-dao",))
        self.assertIn('name="bg" value="bien-dao"', html)
        self.assertIn('name="bg" value="vu-tru" disabled', html)
        self.assertIn("Chưa có file ảnh", html)
        # Nen thieu file khong duoc danh dau chon san.
        self.assertNotIn('name="bg" value="vu-tru" checked', html)


class TestPhotoBgCss(unittest.TestCase):
    def test_css_rules_for_every_photo_preset(self):
        for preset_id in ui_store.PHOTO_BG_PRESETS:
            self.assertIn(
                'html[data-bg="%s"] body::before' % preset_id, APP_CSS,
                preset_id)
            self.assertIn(
                'url("/static/bg/%s")' % preset_id, APP_CSS, preset_id)
            self.assertIn(
                'html[data-bg][data-bg="%s"] body::after' % preset_id,
                APP_CSS, preset_id)
            self.assertIn(
                ".appearance-bg-thumb--%s" % preset_id, APP_CSS,
                preset_id)
        self.assertNotIn('style="', APP_CSS)

    def test_bg_option_cards_compact_horizontal(self):
        # Sua 22:44: the nen thap, anh thu nho + ten nam ngang,
        # ten khong bi cat giua chu; luoi cot rong hon.
        grid = _block(APP_CSS, ".appearance-options--bg")
        self.assertIn("minmax(260px, 1fr)", grid)
        card = _block(
            APP_CSS, ".gd4-settings-page .appearance-option--bg")
        self.assertIn("min-height: 56px", card)
        label = _block(
            APP_CSS, ".appearance-option--bg .appearance-option-label")
        self.assertIn("overflow-wrap: normal", label)
        self.assertIn("word-break: normal", label)
        thumb = _block(APP_CSS, ".appearance-bg-thumb--photo")
        self.assertIn("width: 56px", thumb)
        self.assertIn("height: 36px", thumb)

    def test_overlay_alpha_75_contrast_worst_case(self):
        # Alpha phu 0.75 = do noi 25% theo chieu moi (23:22).
        light = _tokens(_block(APP_CSS, ":root"))
        dark = _tokens(_block(APP_CSS, 'html[data-theme="hades"]'))
        cases = (
            (light, (242, 240, 235)),
            (dark, (4, 6, 15)),
        )
        for tokens, overlay_rgb in cases:
            text_rgb = _hex_rgb(tokens["--text"])
            for photo_rgb in ((0, 0, 0), (255, 255, 255)):
                bg_rgb = _composite(overlay_rgb, 0.75, photo_rgb)
                self.assertGreaterEqual(
                    _contrast(text_rgb, bg_rgb), 4.5,
                    (tokens.get("--text"), photo_rgb))


if __name__ == "__main__":
    unittest.main()
