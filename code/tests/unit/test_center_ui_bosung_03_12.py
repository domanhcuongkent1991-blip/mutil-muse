#!/usr/bin/env python3
"""Test bổ sung giao diện 03/12/2026 (21:31–21:41).

Phạm vi:
1. Phông nền tự chọn bằng ảnh: tải ảnh multipart (PNG/JPG/WebP
   theo magic bytes, tối đa 5 MB, tên file cố định phía máy chủ),
   phục vụ qua /static/bg-custom cùng nguồn (CSP img-src 'self'
   giữ nguyên), khóa bg="custom", độ nổi phông nền bg-overlay
   thanh trượt 0–100% (sửa 22:47, chốt chiều 23:22 03/12/2026:
   100% nền hiện hoàn toàn, 0% nền dịu nhất),
   nút gỡ ảnh đưa nền về mặc định, audit + CSRF + đăng nhập như
   các POST hiện có. Nền áp ở lớp nền trang toàn giao diện.
2. Định dạng chữ: font-family (phông hệ thống đóng gói sẵn),
   font-weight, line-height lưu qua ui-prefs, áp qua data-* +
   token CSS, reset-appearance về mặc định, giá trị lạ -> 400.
3. Kho file: cột hành động đủ rộng, chữ nút một dòng; (sửa
   22:42 03/12/2026) cột Người gửi/Phòng một dòng, Vị trí lưu
   chỉ ngắt tại dấu gạch, Trạng thái chỉ ngắt tại khoảng trắng.
4. Chat: khung cao trọn vùng còn trống, vùng tin cuộn bên trong,
   ô nhập dính đáy cùng khung (hợp đồng DOM/JS giữ nguyên);
   (sửa 22:43 03/12/2026) khung nâng sát thanh trên, cao thêm.
5. (Sửa 22:47, chốt chiều 23:22 03/12/2026) Thanh trượt độ nổi
   phông nền 0–100% lưu phía máy chủ, áp cho nền ảnh có sẵn và
   ảnh tự chọn; alpha lớp phủ = 100 − độ nổi.

unittest, stdlib-only. Mật khẩu/token trong test là mẫu giả rõ
ràng; ảnh test là byte giả đúng magic bytes (tầng lưu chỉ kiểm
magic bytes, không giải mã ảnh).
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

from pc.center import center_store  # noqa: E402
from pc.ui import ui_app, ui_auth, ui_pages, ui_store  # noqa: E402
from pc.ui.ui_static import APP_CSS  # noqa: E402

PASSWORD = "mat-khau-gia-bosung-03-12"

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 64
WEBP_BYTES = b"RIFF\x40\x00\x00\x00WEBP" + b"\x00" * 64


def _tokens(block):
    return dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*([^;]+);", block))


def _block(css, selector):
    match = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
    return match.group(1) if match else ""


def _media_block(css, query):
    # Cung mot truy van media co the xuat hien o nhieu khoi —
    # gop tat ca khoi khop truy van (nhu test MuseHub GĐ1).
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


class BosungFixture(unittest.TestCase):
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

    def audit_entries(self):
        path = self.root / "ui-config" / "audit.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in
                path.read_text(encoding="utf-8").splitlines()
                if line.strip()]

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

    def post_upload(self, session_cookie, csrf_token, data,
                    filename="anh-nen.png", content_type="image/png",
                    action="upload-bg-custom"):
        boundary = "----bosung-boundary-03-12"
        parts = []
        for name, value in (("csrf_token", csrf_token),
                            ("action", action),
                            ("next", "/settings#nhom-giao-dien")):
            parts.append(
                ("--%s\r\nContent-Disposition: form-data; "
                 "name=\"%s\"\r\n\r\n%s\r\n"
                 % (boundary, name, value)).encode("utf-8"))
        parts.append(
            ("--%s\r\nContent-Disposition: form-data; "
             "name=\"bg_file\"; filename=\"%s\"\r\n"
             "Content-Type: %s\r\n\r\n"
             % (boundary, filename, content_type)).encode("utf-8")
            + data + b"\r\n")
        parts.append(("--%s--\r\n" % boundary).encode("utf-8"))
        return self.app.handle(self.request(
            "POST", "/api/ui-prefs",
            headers={"Cookie": session_cookie},
            body=b"".join(parts),
            content_type="multipart/form-data; boundary=" + boundary))

    def bg_files(self):
        base = self.root / "ui-config"
        return sorted(p.name for p in base.glob("bg-custom.*"))


class TestCustomBgStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "ui-config").mkdir()

    def test_detect_magic_bytes(self):
        self.assertEqual(ui_store.detect_custom_bg(PNG_BYTES),
                         ("png", "image/png"))
        self.assertEqual(ui_store.detect_custom_bg(JPG_BYTES),
                         ("jpg", "image/jpeg"))
        self.assertEqual(ui_store.detect_custom_bg(WEBP_BYTES),
                         ("webp", "image/webp"))
        self.assertIsNone(ui_store.detect_custom_bg(b"khong phai anh"))
        self.assertIsNone(ui_store.detect_custom_bg(b""))
        self.assertIsNone(ui_store.detect_custom_bg(b"\x89PNG"))

    def test_save_load_remove_round_trip(self):
        ext, ctype = ui_store.save_custom_bg(self.root, PNG_BYTES)
        self.assertEqual((ext, ctype), ("png", "image/png"))
        path = self.root / "ui-config" / "bg-custom.png"
        self.assertEqual(path.read_bytes(), PNG_BYTES)
        self.assertTrue(ui_store.has_custom_bg(self.root))
        data, loaded_type = ui_store.load_custom_bg(self.root)
        self.assertEqual(data, PNG_BYTES)
        self.assertEqual(loaded_type, "image/png")
        # Tai anh khac dinh dang: thay the, chi con 1 file.
        ui_store.save_custom_bg(self.root, WEBP_BYTES)
        self.assertFalse(path.exists())
        self.assertTrue(
            (self.root / "ui-config" / "bg-custom.webp").exists())
        self.assertEqual(ui_store.remove_custom_bg(self.root), "webp")
        self.assertFalse(ui_store.has_custom_bg(self.root))
        self.assertIsNone(ui_store.load_custom_bg(self.root))
        self.assertIsNone(ui_store.remove_custom_bg(self.root))

    def test_save_rejects_invalid_and_oversize_without_write(self):
        with self.assertRaises(ValueError):
            ui_store.save_custom_bg(self.root, b"GIF89a" + b"\x00" * 32)
        with self.assertRaises(ValueError):
            ui_store.save_custom_bg(
                self.root,
                PNG_BYTES + b"\x00" * ui_store.CUSTOM_BG_MAX_BYTES)
        with self.assertRaises(ValueError):
            ui_store.save_custom_bg(self.root, b"")
        self.assertEqual(
            list((self.root / "ui-config").glob("bg-custom.*")), [])

    def test_corrupt_file_on_disk_counts_as_no_bg(self):
        (self.root / "ui-config" / "bg-custom.png").write_bytes(
            b"khong phai png")
        self.assertFalse(ui_store.has_custom_bg(self.root))
        self.assertIsNone(ui_store.load_custom_bg(self.root))

    def test_bg_custom_downgrades_when_file_gone(self):
        ui_store.save_custom_bg(self.root, JPG_BYTES)
        ui_store.set_ui_appearance(self.root, {"bg": "custom"})
        self.assertEqual(
            ui_store.load_ui_appearance(self.root)["bg"], "custom")
        (self.root / "ui-config" / "bg-custom.jpg").unlink()
        self.assertEqual(
            ui_store.load_ui_appearance(self.root)["bg"], "none")


class TestFontKeysStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "ui-config").mkdir()

    def test_defaults(self):
        appearance = ui_store.load_ui_appearance(self.root)
        self.assertEqual(appearance["bg-overlay"], "50")
        self.assertEqual(appearance["font-family"], "mac-dinh")
        self.assertEqual(appearance["font-weight"], "thuong")
        self.assertEqual(appearance["line-height"], "vua")

    def test_round_trip_and_reset(self):
        ui_store.set_ui_appearance(self.root, {
            "font-family": "serif", "font-weight": "dam",
            "line-height": "thoang", "bg-overlay": "75"})
        appearance = ui_store.load_ui_appearance(self.root)
        self.assertEqual(appearance["font-family"], "serif")
        self.assertEqual(appearance["font-weight"], "dam")
        self.assertEqual(appearance["line-height"], "thoang")
        self.assertEqual(appearance["bg-overlay"], "75")
        ui_store.reset_ui_appearance(self.root)
        appearance = ui_store.load_ui_appearance(self.root)
        self.assertEqual(appearance["font-family"], "mac-dinh")
        self.assertEqual(appearance["font-weight"], "thuong")
        self.assertEqual(appearance["line-height"], "vua")
        self.assertEqual(appearance["bg-overlay"], "50")

    def test_strange_values_rejected(self):
        for values in ({"font-family": "comic-sans"},
                       {"font-weight": "sieu-dam"},
                       {"line-height": "rong"},
                       {"bg-overlay": "101"},
                       {"bg-overlay": "-1"},
                       {"bg-overlay": "sáu mươi"}):
            with self.assertRaises(ValueError):
                ui_store.set_ui_appearance(self.root, values)

    def test_bg_overlay_slider_percent_round_trip(self):
        # Thanh truot phan tram (22:47 03/12/2026): muc le 60%
        # luu/doc duoc; hai dau 0/100 cung hop le; reset ve 50.
        for pct in ("60", "0", "100", "37"):
            ui_store.set_ui_appearance(
                self.root, {"bg-overlay": pct})
            self.assertEqual(
                ui_store.load_ui_appearance(self.root)["bg-overlay"],
                pct)
        ui_store.reset_ui_appearance(self.root)
        self.assertEqual(
            ui_store.load_ui_appearance(self.root)["bg-overlay"],
            "50")

    def test_settings_old_client_six_keys_still_works(self):
        ui_store.set_ui_appearance(self.root, {"font-family": "mono"})
        _old, new, _ot, _nt = ui_store.set_ui_appearance_settings(
            self.root, {
                "accent": "hong-dam", "bg": "dem-sau",
                "font-size": "lon", "density": "gon",
                "radius": "tron", "glass": "nhe"}, "dark")
        # Khoa bo sung vang mat: giu nguyen gia tri hien tai.
        self.assertEqual(new["font-family"], "mono")
        self.assertEqual(new["accent"], "hong-dam")

    def test_settings_new_key_strange_rejected(self):
        valid = {
            "accent": "tim", "bg": "none", "font-size": "vua",
            "density": "thoang", "radius": "vua", "glass": "vua",
            "font-family": "phong-la"}
        with self.assertRaises(ValueError):
            ui_store.set_ui_appearance_settings(
                self.root, valid, "light")


class TestCustomBgHandler(BosungFixture):
    def test_upload_valid_png_serves_and_applies_everywhere(self):
        cookie, csrf = self.login()
        resp = self.post_upload(cookie, csrf, PNG_BYTES)
        self.assertEqual(resp.status, 302, resp.body[:200])
        self.assertEqual(resp.headers.get("Location"),
                         "/settings#nhom-giao-dien")
        self.assertEqual(self.bg_files(), ["bg-custom.png"])
        self.assertEqual(
            ui_store.load_ui_appearance(self.root)["bg"], "custom")
        resp = self.get("/static/bg-custom", cookie)
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.headers.get("Content-Type"), "image/png")
        self.assertEqual(resp.body, PNG_BYTES)
        # Nen ap toan giao dien: trang chinh + Cai dat deu mang
        # data-bg="custom".
        for path in ("/", "/settings"):
            html = self.get(path, cookie).body.decode()
            self.assertIn('data-bg="custom"', html, path)
            self.assertIn('data-bg-overlay="50"', html, path)
        audits = self.audit_entries()
        self.assertEqual(
            len([e for e in audits
                 if e["action"] == "ui-prefs-bg-custom"]), 1)
        self.assertEqual(
            len([e for e in audits
                 if e["action"] == "ui-prefs-appearance"]), 1)

    def test_upload_jpg_and_webp_content_types(self):
        cookie, csrf = self.login()
        self.post_upload(cookie, csrf, JPG_BYTES,
                         filename="x.jpg", content_type="image/jpeg")
        resp = self.get("/static/bg-custom", cookie)
        self.assertEqual(resp.headers.get("Content-Type"), "image/jpeg")
        self.post_upload(cookie, csrf, WEBP_BYTES,
                         filename="x.webp", content_type="image/webp")
        resp = self.get("/static/bg-custom", cookie)
        self.assertEqual(resp.headers.get("Content-Type"), "image/webp")
        self.assertEqual(self.bg_files(), ["bg-custom.webp"])

    def test_upload_invalid_magic_400_no_write(self):
        cookie, csrf = self.login()
        resp = self.post_upload(cookie, csrf, b"day la text thuong",
                                filename="gia-mao.png")
        self.assertEqual(resp.status, 400)
        self.assertEqual(self.bg_files(), [])
        self.assertEqual(
            ui_store.load_ui_appearance(self.root)["bg"], "none")

    def test_upload_oversize_400_no_write(self):
        cookie, csrf = self.login()
        big = PNG_BYTES + b"\x00" * ui_store.CUSTOM_BG_MAX_BYTES
        resp = self.post_upload(cookie, csrf, big)
        self.assertEqual(resp.status, 400)
        self.assertEqual(self.bg_files(), [])

    def test_upload_requires_login_and_csrf(self):
        cookie, csrf = self.login()
        resp = self.post_upload("", csrf, PNG_BYTES)
        self.assertEqual(resp.status, 302)
        self.assertEqual(resp.headers.get("Location"), "/login")
        resp = self.post_upload(cookie, "csrf-sai", PNG_BYTES)
        self.assertEqual(resp.status, 403)
        self.assertEqual(self.bg_files(), [])

    def test_bg_custom_route_requires_login(self):
        cookie, csrf = self.login()
        self.post_upload(cookie, csrf, PNG_BYTES)
        resp = self.app.handle(self.request("GET", "/static/bg-custom"))
        self.assertEqual(resp.status, 302)
        self.assertEqual(resp.headers.get("Location"), "/login")
        self.assertNotEqual(resp.body, PNG_BYTES)

    def test_remove_bg_returns_to_default(self):
        cookie, csrf = self.login()
        self.post_upload(cookie, csrf, PNG_BYTES)
        resp = self.post_prefs(cookie, csrf, {
            "action": "remove-bg-custom",
            "next": "/settings#nhom-giao-dien"})
        self.assertEqual(resp.status, 302)
        self.assertEqual(self.bg_files(), [])
        self.assertEqual(
            ui_store.load_ui_appearance(self.root)["bg"], "none")
        resp = self.get("/static/bg-custom", cookie)
        self.assertEqual(resp.status, 404)
        audits = [e for e in self.audit_entries()
                  if e["action"] == "ui-prefs-bg-custom"]
        self.assertEqual(len(audits), 2)

    def test_set_appearance_custom_without_image_400(self):
        cookie, csrf = self.login()
        resp = self.post_prefs(cookie, csrf, {
            "action": "set-appearance", "theme": "light",
            "accent": "tim", "bg": "custom", "font-size": "vua",
            "density": "thoang", "radius": "vua", "glass": "vua",
            "next": "/settings"})
        self.assertEqual(resp.status, 400)
        self.assertEqual(
            ui_store.load_ui_appearance(self.root)["bg"], "none")

    def test_user_filename_not_used_for_storage(self):
        cookie, csrf = self.login()
        resp = self.post_upload(
            cookie, csrf, PNG_BYTES,
            filename="../../ui_prefs.json")
        self.assertEqual(resp.status, 302)
        self.assertEqual(self.bg_files(), ["bg-custom.png"])
        self.assertFalse((self.root / "ui_prefs.json").exists())


class TestFontKeysHandler(BosungFixture):
    def _form(self, **overrides):
        form = {
            "action": "set-appearance", "theme": "dark",
            "accent": "xanh-ngoc", "bg": "be-am", "bg-overlay": "75",
            "font-size": "lon", "font-family": "serif",
            "font-weight": "dam", "line-height": "thoang",
            "density": "gon", "radius": "tron", "glass": "nhe",
            "next": "/settings#nhom-giao-dien"}
        form.update(overrides)
        return form

    def test_save_apply_and_audit(self):
        cookie, csrf = self.login()
        resp = self.post_prefs(cookie, csrf, self._form())
        self.assertEqual(resp.status, 302, resp.body[:200])
        appearance = ui_store.load_ui_appearance(self.root)
        self.assertEqual(appearance["font-family"], "serif")
        self.assertEqual(appearance["font-weight"], "dam")
        self.assertEqual(appearance["line-height"], "thoang")
        self.assertEqual(appearance["bg-overlay"], "75")
        html = self.get("/", cookie).body.decode()
        for attr in ('data-font-family="serif"',
                     'data-font-weight="dam"',
                     'data-line-height="thoang"',
                     'data-bg-overlay="75"'):
            self.assertIn(attr, html)
        audits = [e for e in self.audit_entries()
                  if e["action"] == "ui-prefs-appearance"]
        self.assertEqual(len(audits), 10)

    def test_bg_overlay_slider_60_saves_and_applies(self):
        cookie, csrf = self.login()
        resp = self.post_prefs(
            cookie, csrf, self._form(**{"bg-overlay": "60"}))
        self.assertEqual(resp.status, 302, resp.body[:200])
        self.assertEqual(
            ui_store.load_ui_appearance(self.root)["bg-overlay"],
            "60")
        html = self.get("/", cookie).body.decode()
        self.assertIn('data-bg-overlay="60"', html)
        resp = self.post_prefs(
            cookie, csrf, self._form(**{"bg-overlay": "101"}))
        self.assertEqual(resp.status, 400)
        self.assertEqual(
            ui_store.load_ui_appearance(self.root)["bg-overlay"],
            "60")

    def test_strange_font_value_400_no_write(self):
        cookie, csrf = self.login()
        self.post_prefs(cookie, csrf, self._form())
        before = (self.root / "ui-config" / "ui_prefs.json").read_bytes()
        resp = self.post_prefs(
            cookie, csrf, self._form(**{"font-family": "phong-la"}))
        self.assertEqual(resp.status, 400)
        self.assertEqual(
            (self.root / "ui-config" / "ui_prefs.json").read_bytes(),
            before)

    def test_old_client_without_new_keys_keeps_values(self):
        cookie, csrf = self.login()
        self.post_prefs(cookie, csrf, self._form())
        form = self._form(accent="tim")
        for key in ("bg-overlay", "font-family", "font-weight",
                    "line-height"):
            del form[key]
        resp = self.post_prefs(cookie, csrf, form)
        self.assertEqual(resp.status, 302)
        appearance = ui_store.load_ui_appearance(self.root)
        self.assertEqual(appearance["font-family"], "serif")
        self.assertEqual(appearance["accent"], "tim")

    def test_reset_appearance_resets_font_keys_keeps_bg_file(self):
        cookie, csrf = self.login()
        self.post_upload(cookie, csrf, PNG_BYTES)
        self.post_prefs(cookie, csrf, self._form(bg="custom"))
        resp = self.post_prefs(cookie, csrf, {
            "action": "reset-appearance", "next": "/settings"})
        self.assertEqual(resp.status, 302)
        appearance = ui_store.load_ui_appearance(self.root)
        self.assertEqual(appearance["font-family"], "mac-dinh")
        self.assertEqual(appearance["font-weight"], "thuong")
        self.assertEqual(appearance["line-height"], "vua")
        self.assertEqual(appearance["bg-overlay"], "50")
        self.assertEqual(appearance["bg"], "none")
        # Anh tren dia duoc giu, chi khoa bg ve mac dinh.
        self.assertTrue(ui_store.has_custom_bg(self.root))

    def test_settings_page_forms_and_checked(self):
        cookie, csrf = self.login()
        html = self.get("/settings", cookie).body.decode()
        self.assertIn('value="upload-bg-custom"', html)
        self.assertIn('enctype="multipart/form-data"', html)
        self.assertIn('name="bg_file"', html)
        self.assertIn('accept="image/png,image/jpeg,image/webp"', html)
        self.assertNotIn('value="remove-bg-custom"', html)
        self.assertNotIn('name="bg" value="custom"', html)
        for name, values in (
                ("font-family", ("mac-dinh", "he-thong", "serif",
                                 "mono", "rounded")),
                ("font-weight", ("thuong", "dam")),
                ("line-height", ("gon", "vua", "thoang"))):
            for value in values:
                self.assertIn('name="%s" value="%s"' % (name, value),
                              html, (name, value))
        # Thanh truot do noi phong nen thay 4 muc co dinh.
        self.assertIn("Độ nổi phông nền", html)
        self.assertIn("100% (nền hiện rõ nhất)", html)
        self.assertIn("0% (nền dịu nhất)", html)
        self.assertIn('<input type="range" id="bg-overlay" '
                      'name="bg-overlay" min="0" max="100" '
                      'step="1" value="50">', html)
        self.assertIn('<output id="bg-overlay-value" '
                      'for="bg-overlay">50%</output>', html)
        self.assertNotIn('name="bg-overlay" value="75"', html)
        self.post_upload(cookie, csrf, PNG_BYTES)
        self.post_prefs(cookie, csrf, self._form(bg="custom"))
        html = self.get("/settings", cookie).body.decode()
        self.assertIn('value="remove-bg-custom"', html)
        self.assertIn('name="bg" value="custom" checked', html)
        self.assertIn('name="font-family" value="serif" checked', html)
        self.assertIn('step="1" value="75">', html)
        self.assertIn('for="bg-overlay">75%</output>', html)


class TestBosungCss(unittest.TestCase):
    def test_custom_bg_and_overlay_rules(self):
        self.assertIn('url("/static/bg-custom")', APP_CSS)
        self.assertIn('html[data-bg][data-bg="custom"] body::after',
                      APP_CSS)
        self.assertIn("background: var(--bg-overlay)", APP_CSS)
        root = _tokens(_block(APP_CSS, ":root"))
        self.assertEqual(root["--bg-overlay"], "rgba(242, 240, 235, 0.5)")
        for level in ("0", "25", "60", "75", "100"):
            self.assertIn('html[data-bg-overlay="%s"]' % level, APP_CSS)
            self.assertIn(
                'html[data-theme="hades"][data-bg-overlay="%s"]' % level,
                APP_CSS)
            self.assertIn(
                'html[data-theme="system"][data-bg-overlay="%s"]'
                % level, APP_CSS)
        # Chieu do noi (chot 23:22): alpha phu = 100 - do noi.
        # 60% noi -> alpha 0.4; 100% nen hien hoan toan -> 0;
        # 0% nen diu nhat -> alpha 1.
        for level, expected in (("60", 0.4), ("100", 0.0),
                                ("0", 1.0), ("50", 0.5)):
            _rgb, alpha = _rgba(_tokens(_block(
                APP_CSS,
                'html[data-bg-overlay="%s"]' % level))["--bg-overlay"])
            self.assertEqual(alpha, expected, level)
        # Thanh truot + JS cap nhat so phan tram khi keo.
        slider = _block(APP_CSS, '.bg-overlay-slider input[type="range"]')
        self.assertIn("min-height: 44px", slider)
        self.assertIn("accent-color: var(--accent)", slider)
        from pc.ui.ui_static import APP_JS
        self.assertIn('"bg-overlay-value"', APP_JS)
        self.assertIn('slider.value + "%"', APP_JS)

    def test_font_tokens_and_rules(self):
        self.assertIn("font-family: var(--font-family)", APP_CSS)
        self.assertIn("font-weight: var(--fw-base)", APP_CSS)
        self.assertIn("line-height: var(--lh-base)", APP_CSS)
        for value in ("he-thong", "serif", "mono", "rounded"):
            self.assertIn('html[data-font-family="%s"]' % value, APP_CSS)
        self.assertIn('html[data-font-weight="dam"] { --fw-base: 600; }',
                      APP_CSS)
        self.assertIn('html[data-line-height="gon"] { --lh-base: 1.4; }',
                      APP_CSS)
        self.assertIn(
            'html[data-line-height="thoang"] { --lh-base: 1.75; }',
            APP_CSS)
        # Khong tai phong ngoai.
        self.assertNotIn("@font-face", APP_CSS)
        self.assertNotIn("http://", APP_CSS)
        self.assertNotIn("https://", APP_CSS)

    def test_overlay_contrast_at_highest_level(self):
        # Lop phu alpha 0.75 (do noi 25% theo chieu moi) voi anh
        # xau nhat (den o theme sang, trang o theme toi): chu
        # chinh tren lop phu phai >= 4,5:1. So do tu token that:
        # sang 7,11:1, toi 7,79:1.
        root = _tokens(_block(APP_CSS, ":root"))
        hades = dict(root)
        hades.update(_tokens(_block(APP_CSS, 'html[data-theme="hades"]')))
        cases = (
            ("sang", root, 'html[data-bg-overlay="25"]', (0, 0, 0)),
            ("toi", hades,
             'html[data-theme="hades"][data-bg-overlay="25"]',
             (255, 255, 255)),
        )
        for name, theme_tokens, selector, worst_image in cases:
            overlay_rgb, alpha = _rgba(
                _tokens(_block(APP_CSS, selector))["--bg-overlay"])
            self.assertEqual(alpha, 0.75, name)
            composite = tuple(
                round(alpha * o + (1 - alpha) * w)
                for o, w in zip(overlay_rgb, worst_image))
            ratio = _contrast(_hex_rgb(theme_tokens["--text"]),
                              composite)
            self.assertGreaterEqual(
                ratio, 4.5, "%s: %.2f" % (name, ratio))
            # Be mat dac chua chu van dat chuan o moi muc phu.
            for surface in ("--surface", "--surface2", "--page"):
                self.assertGreaterEqual(
                    _contrast(_hex_rgb(theme_tokens["--text"]),
                              _hex_rgb(theme_tokens[surface])),
                    4.5, (name, surface))

    def test_files_table_action_column(self):
        table = _block(APP_CSS, ".files-table")
        self.assertIn("min-width: 1424px", table)
        # Sua 22:42: Nguoi gui/Phong mot dong, Vi tri luu chi
        # ngat tai dau gach, Trang thai chi ngat tai khoang trang.
        sender = _block(APP_CSS, ".files-table .file-sender")
        self.assertIn("min-width: 200px", sender)
        self.assertIn("white-space: nowrap", sender)
        self.assertIn("overflow-wrap: normal", sender)
        store = _block(APP_CSS, ".files-table .file-store")
        self.assertIn("min-width: 280px", store)
        self.assertIn("overflow-wrap: normal", store)
        room = _block(APP_CSS, ".files-table .file-room")
        self.assertIn("white-space: nowrap", room)
        state = _block(APP_CSS, ".files-table .file-state")
        self.assertIn("overflow-wrap: normal", state)
        actions = _block(APP_CSS, ".files-table .file-actions")
        self.assertIn("min-width: 96px", actions)
        self.assertIn("white-space: nowrap", actions)
        button = _block(APP_CSS, ".files-table .file-actions button")
        self.assertIn("white-space: nowrap", button)
        wrap = _block(APP_CSS, ".files-table-wrap")
        self.assertIn("overflow-x: auto", wrap)
        mobile = _media_block(APP_CSS, "@media (max-width: 720px)")
        self.assertIn(".files-table { min-width: 0; }", mobile)

    def test_chat_full_height_frame(self):
        block = _media_block(APP_CSS, "@media (min-width: 721px)")
        section = _block(block, ".center-chat-section")
        self.assertIn("display: flex", section)
        # Sua 22:43: khung len sat thanh tren (tieu de trang/muc
        # an khoi dong chay), cao them phan da giai phong.
        self.assertIn("height: calc(100dvh - 124px)", section)
        self.assertIn("margin-top: 8px", section)
        self.assertIn("body.has-chat-tab > h1", block)
        self.assertIn(".center-chat-section > h2", block)
        html = ui_pages.dashboard_page_html(
            "<p>fragment</p>", "csrf",
            fragment_url="/fragments/dashboard?tab=chat&room=chung")
        self.assertIn('class="has-tabs has-chat-tab"', html)
        main = _block(block, ".center-chat-main")
        self.assertIn("flex-direction: column", main)
        self.assertIn("background: var(--surface)", main)
        self.assertIn("border-radius: var(--radius-lg)", main)
        wrap = _block(block, ".center-chat-box-wrap")
        self.assertIn("flex: 1", wrap)
        self.assertIn("min-height: 280px", wrap)
        box = _block(APP_CSS, ".center-chat-box")
        self.assertIn("overflow-y: auto", box)
        form = _block(block, ".center-chat-form")
        self.assertIn("margin-top: auto", form)
        self.assertIn("flex: 0 0 auto", form)
        # Form khong con the rieng tren desktop: ke ngan trong
        # khung chung, khong bong/bien the rieng.
        gd3 = _block(block, ".gd3-chat .center-chat-form")
        self.assertIn("border-top: 1px solid var(--border)", gd3)
        self.assertIn("box-shadow: none", gd3)
        # Dem day vung cuon: bong bong cuoi khong cat sat mep.
        self.assertIn(".center-chat-box::after", APP_CSS)

    def test_csp_unchanged_and_no_inline(self):
        self.assertIn("img-src 'self'", ui_app.CSP)
        self.assertNotIn("data:", ui_app.CSP)
        html = ui_pages.ui_settings_page_html(
            {}, "tok", bg_custom=True,
            appearance={"bg": "custom", "font-family": "mono"})
        self.assertNotIn('style="', html)
        self.assertIsNone(re.search(r"\son(click|submit|change)=", html))
        self.assertIn('name="bg" value="custom" checked', html)


if __name__ == "__main__":
    unittest.main()
