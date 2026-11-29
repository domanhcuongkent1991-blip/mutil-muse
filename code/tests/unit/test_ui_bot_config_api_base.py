#!/usr/bin/env python3
"""Test đợt vá sau GĐ0 — nhóm 2: UI ghi api_base_url khi tạo bot.

Lỗi thật sáng 16/11: config bot tạo qua UI thiếu api_base_url nên tai
thoát lỗi lặp 79 lần. Sửa: _handle_bot_new ghi đúng địa chỉ vừa dùng
để kiểm tra token (từ platform_endpoints.json do agent PC cấu hình) —
KHÔNG hard-code host thật (rào chắn cấm). URL trong test là địa chỉ
giả trên loopback, phân biệt theo nền tảng.
"""

import json
import re
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from urllib.parse import urlencode

from pc.ui import ui_app, ui_auth

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "pc" / "gateway"))

import gateway_main  # noqa: E402

PASSWORD = "Mat-khau-dai-de-test-123"
ZALO_ENDPOINT = "http://127.0.0.1:9/zalo-api"
TELEGRAM_ENDPOINT = "http://127.0.0.1:9/telegram-api"


class CreateFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "config").mkdir()
        (self.root / "secrets").mkdir()
        (self.root / "ui-config").mkdir()
        hashed = ui_auth.hash_password(PASSWORD, n=2 ** 10, r=8, p=1)
        (self.root / "ui-config" / "password.hash").write_text(hashed + "\n")
        (self.root / "ui-config" / "platform_endpoints.json").write_text(
            json.dumps({"zalo": ZALO_ENDPOINT,
                        "telegram": TELEGRAM_ENDPOINT}))
        (self.root / "registry.json").write_text(
            json.dumps({"version": 1, "bots": {}}))
        self.app = ui_app.UiApp(
            self.root,
            unit_runner=lambda a, b: (0, "ok"),
            unit_status_fn=lambda bot_id: "inactive",
            tailscale_fn=lambda: {"up": True, "ip": "100.64.0.5"},
            log_fn=lambda bot_id, limit=50: [],
            verify_fn=lambda p, u, t: (True, {"id": "999"}))

    def request(self, method, path, form=None, headers=None):
        body = b""
        hdrs = dict(headers or {})
        if form is not None:
            body = urlencode(form).encode("utf-8")
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        return ui_app.Request(method, path, query={}, headers=hdrs, body=body)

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

    def post(self, path, session_cookie, csrf_token, form=None):
        payload = dict(form or {})
        payload["csrf_token"] = csrf_token
        return self.app.handle(self.request(
            "POST", path, form=payload,
            headers={"Cookie": session_cookie}))

    def _new_bot_form(self, bot_id, platform):
        return {
            "bot_id": bot_id, "display_name": "Bot %s" % bot_id,
            "platform": platform, "bot_kind": "one_to_one",
            "allowed_chats": "chat9", "owner_sender_ids": "o1",
            "default_sender_policy": "deny", "group_privacy": "on",
            "token": "FAKETOKEN123",
        }

    def read_config(self, bot_id):
        return json.loads(
            (self.root / "config" / ("%s.json" % bot_id)).read_text())


class TestCreateWritesApiBaseUrl(CreateFixture):
    def test_create_zalo_writes_zalo_endpoint(self):
        session_cookie, csrf = self.login()
        resp = self.post("/bots/new", session_cookie, csrf,
                         form=self._new_bot_form("bot-z", "zalo"))
        self.assertEqual(resp.status, 200, resp.body[:200])
        self.assertEqual(self.read_config("bot-z")["api_base_url"],
                         ZALO_ENDPOINT)

    def test_create_telegram_writes_telegram_endpoint(self):
        session_cookie, csrf = self.login()
        resp = self.post("/bots/new", session_cookie, csrf,
                         form=self._new_bot_form("bot-t", "telegram"))
        self.assertEqual(resp.status, 200, resp.body[:200])
        self.assertEqual(self.read_config("bot-t")["api_base_url"],
                         TELEGRAM_ENDPOINT)

    def test_edit_preserves_api_base_url(self):
        session_cookie, csrf = self.login()
        resp = self.post("/bots/new", session_cookie, csrf,
                         form=self._new_bot_form("bot-z", "zalo"))
        self.assertEqual(resp.status, 200, resp.body[:200])
        form = self._new_bot_form("bot-z", "zalo")
        form["display_name"] = "Tên mới"
        resp = self.post("/bots/bot-z/edit", session_cookie, csrf, form=form)
        self.assertEqual(resp.status, 302, resp.body[:200])
        config = self.read_config("bot-z")
        self.assertEqual(config["display_name"], "Tên mới")
        self.assertEqual(config["api_base_url"], ZALO_ENDPOINT)

    def test_missing_endpoints_writes_nothing(self):
        (self.root / "ui-config" / "platform_endpoints.json").unlink()
        session_cookie, csrf = self.login()
        resp = self.post("/bots/new", session_cookie, csrf,
                         form=self._new_bot_form("bot-z", "zalo"))
        self.assertIn("chưa cấu hình", resp.body.decode().lower())
        self.assertFalse((self.root / "config" / "bot-z.json").exists())
        self.assertFalse((self.root / "secrets" / "bot-z.token").exists())


class TestGatewayServesApiBaseUrl(unittest.TestCase):
    """Gateway /config đã có code truyền api_base_url (GĐ2); test này
    khóa hành vi: giá trị UI ghi vào config phải tới được fetcher."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="gateway-config-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "config").mkdir()
        (self.root / "secrets").mkdir()
        (self.root / "data" / "bot-z").mkdir(parents=True)
        (self.root / "registry.json").write_text(json.dumps(
            {"version": 1, "bots": {"bot-z": {"bot_id": "bot-z",
                                              "platform": "zalo"}}}))
        (self.root / "config" / "bot-z.json").write_text(json.dumps({
            "bot_id": "bot-z", "platform": "zalo",
            "display_name": "Bot Z", "bot_kind": "one_to_one",
            "api_base_url": ZALO_ENDPOINT}))
        (self.root / "config" / "bot-z.allowlist.json").write_text(
            json.dumps({"allowed_chats": ["chat1"],
                        "owner_sender_ids": ["o1"],
                        "default_sender_policy": "deny"}))
        secret = "TEST_QUEUE_SECRET_DUMMY_G2"
        (self.root / "secrets" / "bot-z.queue_secret").write_text(secret)
        self.secret = secret
        ctx = gateway_main.GatewayContext(
            self.root,
            gateway_main.parse_cidrs(gateway_main.DEFAULT_ALLOW_CIDRS),
            log_fn=lambda *a: None)
        self.server = gateway_main.make_server(ctx, "127.0.0.1", 0)
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.server_close)
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]

    def test_config_returns_api_base_url(self):
        request = urllib.request.Request(
            self.base + "/v1/bots/bot-z/config",
            headers={"Authorization": "Bearer " + self.secret})
        with urllib.request.urlopen(request, timeout=10) as response:
            body = json.loads(response.read().decode("utf-8"))
        self.assertEqual(body["api_base_url"], ZALO_ENDPOINT)

    def test_config_without_api_base_url_returns_null(self):
        (self.root / "config" / "bot-z.json").write_text(json.dumps({
            "bot_id": "bot-z", "platform": "zalo",
            "display_name": "Bot Z", "bot_kind": "one_to_one"}))
        request = urllib.request.Request(
            self.base + "/v1/bots/bot-z/config",
            headers={"Authorization": "Bearer " + self.secret})
        with urllib.request.urlopen(request, timeout=10) as response:
            body = json.loads(response.read().decode("utf-8"))
        self.assertIsNone(body["api_base_url"])


if __name__ == "__main__":
    unittest.main()
