#!/usr/bin/env python3
"""Test gộp 5 cụm vá CSRF/login do agent PC sửa tay trên PC (diff
15/11 23:38 -> 23:57, gộp nguyên văn vào kho nguồn): _origin_ok ưu
tiên Sec-Fetch-Site; _render_login tái dùng cookie; route favicon;
log chẩn đoán CSRF-FAIL + thông báo 403 mới.
"""

import contextlib
import io
import json
import re
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlencode

from pc.ui import ui_app, ui_auth

PASSWORD = "Mat-khau-dai-de-test-123"


def _request(headers=None, method="POST", path="/login", form=None):
    body = b""
    hdrs = dict(headers or {})
    if form is not None:
        body = urlencode(form).encode("utf-8")
        hdrs["Content-Type"] = "application/x-www-form-urlencoded"
    return ui_app.Request(method, path, query={}, headers=hdrs, body=body)


class OriginFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.app = ui_app.UiApp(self.root)


class TestOriginOkPriority(OriginFixture):
    def test_same_origin_with_origin_null_passes(self):
        # Webview gửi Origin: null dù cùng origin (sec_site=same-origin).
        req = _request({"sec-fetch-site": "same-origin",
                        "origin": "null",
                        "host": "desktop.tailnet:8787"})
        self.assertTrue(self.app._origin_ok(req))

    def test_same_site_wins_over_mismatched_origin(self):
        req = _request({"sec-fetch-site": "same-site",
                        "origin": "https://evil.example",
                        "host": "desktop.tailnet:8787"})
        self.assertTrue(self.app._origin_ok(req))

    def test_none_passes(self):
        req = _request({"sec-fetch-site": "none"})
        self.assertTrue(self.app._origin_ok(req))

    def test_cross_site_blocked_even_with_matching_origin(self):
        req = _request({"sec-fetch-site": "cross-site",
                        "origin": "http://desktop.tailnet:8787",
                        "host": "desktop.tailnet:8787"})
        self.assertFalse(self.app._origin_ok(req))

    def test_missing_fetch_site_falls_back_to_origin_host(self):
        ok = _request({"origin": "http://desktop.tailnet:8787",
                       "host": "desktop.tailnet:8787"})
        self.assertTrue(self.app._origin_ok(ok))
        bad = _request({"origin": "https://evil.example",
                        "host": "desktop.tailnet:8787"})
        self.assertFalse(self.app._origin_ok(bad))

    def test_missing_both_headers_passes(self):
        self.assertTrue(self.app._origin_ok(_request({})))

    def test_empty_fetch_site_falls_back_to_origin_check(self):
        req = _request({"sec-fetch-site": "",
                        "origin": "https://evil.example",
                        "host": "desktop.tailnet:8787"})
        self.assertFalse(self.app._origin_ok(req))


class LoginFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "ui-config").mkdir()
        hashed = ui_auth.hash_password(PASSWORD, n=2 ** 10, r=8, p=1)
        (self.root / "ui-config" / "password.hash").write_text(hashed + "\n")
        self.app = ui_app.UiApp(self.root)

    def _login_csrf_from(self, resp):
        match = re.search(rb'name="login_csrf" value="([^"]+)"', resp.body)
        self.assertIsNotNone(match, resp.body[:300])
        return match.group(1).decode()


class TestRenderLoginReuse(LoginFixture):
    def test_first_visit_sets_cookie(self):
        resp = self.app.handle(_request(method="GET"))
        self.assertEqual(resp.status, 200)
        cookie = resp.headers.get("Set-Cookie", "")
        self.assertIn(ui_app.LOGIN_CSRF_COOKIE + "=", cookie)
        token = cookie.split("=", 1)[1].split(";")[0]
        self.assertEqual(self._login_csrf_from(resp), token)

    def test_reuse_existing_cookie_no_set_cookie(self):
        resp = self.app.handle(_request(
            method="GET",
            headers={"Cookie": "%s=%s" % (ui_app.LOGIN_CSRF_COOKIE,
                                          "TOKEN_DANG_MO")}))

        self.assertEqual(resp.status, 200)
        self.assertNotIn("Set-Cookie", resp.headers)
        self.assertEqual(self._login_csrf_from(resp), "TOKEN_DANG_MO")

    def test_wrong_password_rerender_keeps_form_token(self):
        # Submit sai mật khẩu: form render lại phải dùng đúng token
        # trong cookie để lần submit sau không chết oan.
        resp = self.app.handle(_request(
            form={"password": "sai", "login_csrf": "TOKEN_DANG_MO"},
            headers={"Cookie": "%s=%s" % (ui_app.LOGIN_CSRF_COOKIE,
                                          "TOKEN_DANG_MO")}))
        self.assertEqual(resp.status, 200)
        self.assertIn("Mật khẩu chưa đúng", resp.body.decode())
        self.assertEqual(self._login_csrf_from(resp), "TOKEN_DANG_MO")
        self.assertNotIn("Set-Cookie", resp.headers)


class TestFavicon(LoginFixture):
    def test_favicon_get_204_with_cache(self):
        resp = self.app.handle(_request(method="GET", path="/favicon.ico"))
        self.assertEqual(resp.status, 204)
        self.assertEqual(resp.body, b"")
        self.assertEqual(resp.headers.get("Cache-Control"),
                         "public, max-age=604800")

    def test_favicon_post_not_204(self):
        resp = self.app.handle(_request(method="POST", path="/favicon.ico"))
        self.assertNotEqual(resp.status, 204)


class TestCsrfFailMessageAndLog(LoginFixture):
    def test_403_uses_new_message(self):
        stream = io.StringIO()
        with contextlib.redirect_stderr(stream):
            resp = self.app.handle(_request(
                form={"password": PASSWORD, "login_csrf": "FORM_KHAC"},
                headers={"Cookie": "%s=%s" % (ui_app.LOGIN_CSRF_COOKIE,
                                              "COOKIE_KHAC")}))
        self.assertEqual(resp.status, 403)
        html = resp.body.decode()
        self.assertIn("Không khớp mã bảo mật trang đăng nhập. "
                      "Tải lại trang.", html)
        self.assertNotIn("Phiên đăng nhập đã hết hạn", html)

    def test_csrf_fail_log_has_metadata_only(self):
        stream = io.StringIO()
        with contextlib.redirect_stderr(stream):
            self.app.handle(_request(
                form={"password": PASSWORD, "login_csrf": "FORM_KHAC"},
                headers={"Cookie": "%s=%s" % (ui_app.LOGIN_CSRF_COOKIE,
                                              "COOKIE_KHAC"),
                         "sec-fetch-site": "cross-site",
                         "host": "desktop.tailnet:8787",
                         "user-agent": "TestAgent/1.0"}))
        log = stream.getvalue()
        self.assertIn("CSRF-FAIL:", log)
        self.assertIn("has_form=True", log)
        self.assertIn("has_cookie=True", log)
        self.assertIn("match=False", log)
        self.assertIn("sec_site=cross-site", log)
        # Không lộ giá trị token/cookie trong log.
        self.assertNotIn("FORM_KHAC", log)
        self.assertNotIn("COOKIE_KHAC", log)


if __name__ == "__main__":
    unittest.main()
