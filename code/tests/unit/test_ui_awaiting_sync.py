#!/usr/bin/env python3
"""Test đợt vá sau GĐ0 — nhóm 1: cờ awaiting_muse_sync.

Lỗi thật sáng 16/11: cờ chỉ được ĐẶT lúc tạo bot, không đoạn code nào
xóa, nên nút Bật bị chặn vĩnh viễn dù fetch đầu đã thành công. Hướng
sửa: UI suy trạng thái chờ từ dữ liệu fetch gateway đã ghi
(fetch_count/last_fetch_at), không đọc cờ thô; cờ trong registry chỉ
dọn lười khi bật bot thành công.
"""

import json
import re
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import urlencode

from pc.ui import ui_app, ui_auth, ui_store

PASSWORD = "Mat-khau-dai-de-test-123"
NOW = time.time()


def _iso(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(epoch))


class TestAwaitingHelpers(unittest.TestCase):
    def test_has_fetched_by_count(self):
        state = {"bots": {"bot-a": {"fetch_count": 1,
                                    "last_fetch_at": "2026-11-16T02:00:00+00:00"}}}
        self.assertTrue(ui_store.has_muse_fetched(state, "bot-a"))

    def test_has_fetched_empty_first_batch_counts(self):
        # Đợt fetch đầu rỗng (0 event, trường hợp K3) vẫn đặt
        # fetch_count/last_fetch_at — phải tính là "đã fetch".
        state = {"bots": {"bot-a": {"fetch_count": 1,
                                    "last_fetch_at": "2026-11-16T02:00:00+00:00"}}}
        self.assertTrue(ui_store.has_muse_fetched(state, "bot-a"))

    def test_has_fetched_by_timestamp_only(self):
        state = {"bots": {"bot-a": {"last_fetch_at": "2026-11-16T02:00:00+00:00"}}}
        self.assertTrue(ui_store.has_muse_fetched(state, "bot-a"))

    def test_served_seq_alone_is_not_fetch_signal(self):
        # served_seq chỉ đặt khi có event được phục vụ; đợt rỗng
        # không đặt nó. Không dùng làm tín hiệu "đã fetch".
        state = {"bots": {"bot-a": {"served_seq": 5}}}
        self.assertFalse(ui_store.has_muse_fetched(state, "bot-a"))

    def test_no_entry_means_not_fetched(self):
        self.assertFalse(ui_store.has_muse_fetched({"bots": {}}, "bot-a"))
        self.assertFalse(ui_store.has_muse_fetched({}, "bot-a"))
        self.assertFalse(ui_store.has_muse_fetched(None, "bot-a"))

    def test_bool_count_is_not_a_count(self):
        state = {"bots": {"bot-a": {"fetch_count": True}}}
        self.assertFalse(ui_store.has_muse_fetched(state, "bot-a"))

    def test_flat_shape_fallback(self):
        state = {"bot-a": {"fetch_count": 2}}
        self.assertTrue(ui_store.has_muse_fetched(state, "bot-a"))

    def test_is_awaiting_flag_off(self):
        entry = {"awaiting_muse_sync": False}
        self.assertFalse(ui_store.is_awaiting_muse_sync(entry, {}, "bot-a"))
        self.assertFalse(ui_store.is_awaiting_muse_sync(
            entry, {"bots": {"bot-a": {"fetch_count": 1}}}, "bot-a"))

    def test_is_awaiting_flag_on_no_fetch(self):
        entry = {"awaiting_muse_sync": True}
        self.assertTrue(ui_store.is_awaiting_muse_sync(entry, {}, "bot-a"))

    def test_is_awaiting_flag_on_after_fetch(self):
        entry = {"awaiting_muse_sync": True}
        state = {"bots": {"bot-a": {"fetch_count": 1}}}
        self.assertFalse(
            ui_store.is_awaiting_muse_sync(entry, state, "bot-a"))

    def test_is_awaiting_other_bot_fetch_does_not_count(self):
        entry = {"awaiting_muse_sync": True}
        state = {"bots": {"bot-other": {"fetch_count": 9}}}
        self.assertTrue(ui_store.is_awaiting_muse_sync(entry, state, "bot-a"))

    def test_is_awaiting_non_dict_entry(self):
        self.assertFalse(ui_store.is_awaiting_muse_sync(None, {}, "bot-a"))


class TestAwaitingSummary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_summary_clears_when_fetched(self):
        entry = {"bot_id": "bot-a", "platform": "zalo",
                 "awaiting_muse_sync": True}
        state = {"bots": {"bot-a": {"fetch_count": 2,
                                    "last_fetch_at": _iso(NOW)}}}
        summary = ui_store.bot_summary(self.root, "bot-a", entry,
                                       now=NOW, fetch_state=state)
        self.assertFalse(summary["awaiting_muse_sync"])
        keys = [a["key"] for a in summary["alerts"]]
        self.assertNotIn("awaiting-sync", keys)

    def test_summary_keeps_waiting_without_fetch(self):
        entry = {"bot_id": "bot-a", "platform": "zalo",
                 "awaiting_muse_sync": True}
        summary = ui_store.bot_summary(self.root, "bot-a", entry,
                                       now=NOW, fetch_state={"bots": {}})
        self.assertTrue(summary["awaiting_muse_sync"])
        keys = [a["key"] for a in summary["alerts"]]
        self.assertIn("awaiting-sync", keys)


class AwaitingFlowFixture(unittest.TestCase):
    """Luồng thật qua UiApp.handle: tạo bot -> cờ chờ -> fetch -> bật."""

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
            json.dumps({"zalo": "http://127.0.0.1:9/zalo",
                        "telegram": "http://127.0.0.1:9/telegram"}))
        (self.root / "registry.json").write_text(
            json.dumps({"version": 1, "bots": {}}))
        self.unit_calls = []
        self.app = ui_app.UiApp(
            self.root,
            unit_runner=self._fake_runner,
            unit_status_fn=lambda bot_id: "inactive",
            tailscale_fn=lambda: {"up": True, "ip": "100.64.0.5"},
            log_fn=lambda bot_id, limit=50: [],
            verify_fn=lambda p, u, t: (True, {"id": "999"}))

    def _fake_runner(self, action, bot_id):
        self.unit_calls.append((action, bot_id))
        return 0, "ok"

    def request(self, method, path, form=None, headers=None, query=None):
        body = b""
        hdrs = dict(headers or {})
        if form is not None:
            body = urlencode(form).encode("utf-8")
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        return ui_app.Request(method, path, query=query or {}, headers=hdrs,
                              body=body)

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

    def _new_bot_form(self):
        return {
            "bot_id": "bot-c", "display_name": "Bot C",
            "platform": "zalo", "bot_kind": "one_to_one",
            "allowed_chats": "chat9", "owner_sender_ids": "o1",
            "default_sender_policy": "deny", "group_privacy": "on",
            "token": "FAKETOKEN123",
        }

    def _confirm(self, session_cookie, csrf, bot_id, action):
        resp = self.post("/bots/%s/control" % bot_id, session_cookie, csrf,
                         form={"action": action})
        self.assertEqual(resp.status, 200, resp.body[:200])
        match = re.search(rb'name="confirm_token" value="([^"]+)"',
                          resp.body)
        self.assertIsNotNone(match, resp.body[:300])
        return match.group(1).decode()

    def _execute(self, session_cookie, csrf, bot_id, confirm_token):
        return self.post("/bots/%s/control/execute" % bot_id,
                         session_cookie, csrf,
                         form={"confirm_token": confirm_token})

    def read_registry(self):
        return json.loads((self.root / "registry.json").read_text())

    def write_fetch_state(self, payload):
        (self.root / "gateway-fetch-state.json").write_text(
            json.dumps(payload), encoding="utf-8")


class TestAwaitingFlow(AwaitingFlowFixture):
    def test_create_flag_fetch_enable_full_flow(self):
        session_cookie, csrf = self.login()
        # 1. Tạo bot -> cờ chờ được đặt.
        resp = self.post("/bots/new", session_cookie, csrf,
                         form=self._new_bot_form())
        self.assertEqual(resp.status, 200, resp.body[:200])
        entry = self.read_registry()["bots"]["bot-c"]
        self.assertTrue(entry["awaiting_muse_sync"])
        self.assertFalse(entry["enabled"])
        # 2. Chưa fetch -> bật bị chặn.
        token = self._confirm(session_cookie, csrf, "bot-c", "enable")
        resp = self._execute(session_cookie, csrf, "bot-c", token)
        self.assertIn("đang chờ đồng bộ về Muse", resp.body.decode())
        self.assertEqual(self.unit_calls, [])
        # 3. Fetch đầu thành công (kể cả đợt rỗng) -> hết chờ, bật được.
        self.write_fetch_state({"version": 1, "bots": {
            "bot-c": {"fetch_count": 1,
                      "last_fetch_at": _iso(NOW)}}})
        token = self._confirm(session_cookie, csrf, "bot-c", "enable")
        resp = self._execute(session_cookie, csrf, "bot-c", token)
        self.assertIn("Đã bật bot", resp.body.decode())
        self.assertEqual(self.unit_calls, [("enable", "bot-c")])
        # 4. Dọn lười: cờ trong registry đã xóa cùng lần ghi bật.
        entry = self.read_registry()["bots"]["bot-c"]
        self.assertTrue(entry["enabled"])
        self.assertFalse(entry["awaiting_muse_sync"])

    def test_enable_blocked_when_fetch_state_missing(self):
        session_cookie, csrf = self.login()
        resp = self.post("/bots/new", session_cookie, csrf,
                         form=self._new_bot_form())
        self.assertEqual(resp.status, 200, resp.body[:200])
        # Không có file gateway-fetch-state.json -> vẫn chờ (fail-closed).
        token = self._confirm(session_cookie, csrf, "bot-c", "enable")
        resp = self._execute(session_cookie, csrf, "bot-c", token)
        self.assertIn("đang chờ đồng bộ về Muse", resp.body.decode())
        self.assertEqual(self.unit_calls, [])


if __name__ == "__main__":
    unittest.main()
