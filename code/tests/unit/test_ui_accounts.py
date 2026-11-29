#!/usr/bin/env python3
"""Test khu vực quản lý tài khoản (doc 08 §4, F24/F25, MA2/MA5/MA6).

Không secret thật, không token thật. Fixture tự dựng trong thư mục
tạm, theo đúng mẫu AppFixture của test_ui_app.py.
"""

from __future__ import annotations

import json
import re
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import urlencode

from pc.ui import ui_app, ui_auth, ui_pages, ui_store

PASSWORD = "mat-khau-gia-123"


def _iso(epoch):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


class AccountsFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "config").mkdir()
        (self.root / "secrets").mkdir()
        (self.root / "data" / "bot-a").mkdir(parents=True)
        (self.root / "ui-config").mkdir()

        # T3 v0.2.3: mo het node — test cu kiem noi dung, khong kiem mac dinh node (mac dinh that: 7 dong, xem test_ui_center_t3.py).
        (self.root / "ui-config" / "ui_prefs.json").write_text(
            '{"version": 1, "collapsed": {}}', encoding="utf-8")
        now = time.time()
        self.now = now
        self.write_registry({
            "bot-a": {"bot_id": "bot-a", "platform": "zalo",
                      "display_name": "Bot A", "enabled": True,
                      "paused": False, "awaiting_muse_sync": False,
                      "token_pending_verification": False},
        })
        self.write_config("bot-a", "zalo", "Bot A")
        self.write_allowlist("bot-a", ["chat1"])
        self.write_state("bot-a", now)
        self.write_queue("bot-a", [])
        self.write_fetch_state({"bot-a": {"served_seq": 0}})
        hashed = ui_auth.hash_password(PASSWORD, n=2 ** 10, r=8, p=1)
        (self.root / "ui-config" / "password.hash").write_text(hashed + "\n")
        (self.root / "ui-config" / "platform_endpoints.json").write_text(
            json.dumps({"zalo": "http://127.0.0.1:9",
                        "telegram": "http://127.0.0.1:9"}))
        self.unit_calls = []
        self.verify_result = (True, {"id": "999", "name": "Bot",
                                     "username": None})
        self.app = ui_app.UiApp(
            self.root,
            unit_runner=self._fake_runner,
            unit_status_fn=lambda bot_id: "active",
            tailscale_fn=lambda: {"up": True, "ip": "100.64.0.5"},
            log_fn=lambda bot_id, limit=50: [],
            verify_fn=lambda p, u, t: self.verify_result)

    def _fake_runner(self, action, bot_id):
        self.unit_calls.append((action, bot_id))
        return 0, "ok"

    def write_registry(self, bots):
        (self.root / "registry.json").write_text(
            json.dumps({"version": 1, "bots": bots}), encoding="utf-8")

    def read_registry(self):
        return json.loads((self.root / "registry.json").read_text())

    def write_config(self, bot_id, platform, display_name):
        (self.root / "config" / ("%s.json" % bot_id)).write_text(json.dumps({
            "bot_id": bot_id, "platform": platform,
            "display_name": display_name, "bot_kind": "one_to_one",
            "group_privacy": "on", "default_sender_policy": "deny",
            "api_base_url": "http://127.0.0.1:9"}))

    def write_allowlist(self, bot_id, chats):
        (self.root / "config" / ("%s.allowlist.json" % bot_id)).write_text(
            json.dumps({"allowed_chats": chats, "owner_sender_ids": ["o1"],
                        "default_sender_policy": "deny"}))

    def write_state(self, bot_id, now, **overrides):
        state = {"token_state": "ok", "last_poll_ok": True,
                 "last_poll_at": _iso(now - 30), "updated_at": _iso(now - 30),
                 "queue_latest_seq": 0, "consec_err": 0,
                 "last_error_class": None}
        state.update(overrides)
        (self.root / "data" / bot_id / "state.json").write_text(
            json.dumps(state), encoding="utf-8")

    def write_queue(self, bot_id, rows):
        (self.root / "data" / bot_id / "queue.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
            encoding="utf-8")

    def write_fetch_state(self, payload):
        (self.root / "gateway-fetch-state.json").write_text(
            json.dumps(payload), encoding="utf-8")

    def write_accounts(self, accounts):
        (self.root / "ui-config" / "accounts.json").write_text(
            json.dumps({"accounts": accounts}, ensure_ascii=False),
            encoding="utf-8")

    def read_accounts(self):
        return json.loads(
            (self.root / "ui-config" / "accounts.json").read_text())

    def request(self, method, path, form=None, headers=None, query=None):
        body = b""
        hdrs = dict(headers or {})
        if form is not None:
            body = urlencode(form).encode("utf-8")
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        return ui_app.Request(method, path, query=query or {}, headers=hdrs,
                              body=body, client_ip="127.0.0.1")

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
        headers = {"Cookie": session_cookie}
        resp = self.app.handle(self.request("GET", "/", headers=headers))
        csrf_token = re.search(
            rb'name="csrf_token" value="([^"]+)"', resp.body).group(1).decode()
        return session_cookie, csrf_token

    def post(self, path, session_cookie, csrf_token, form=None):
        payload = dict(form or {})
        payload["csrf_token"] = csrf_token
        return self.app.handle(self.request(
            "POST", path, form=payload,
            headers={"Cookie": session_cookie}))

    def get(self, path, session_cookie, query=None):
        return self.app.handle(self.request(
            "GET", path, headers={"Cookie": session_cookie},
            query=query or {}))

    def audit_entries(self):
        path = self.root / "ui-config" / "audit.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in
                path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def create_account(self, session_cookie, csrf_token, name,
                       notes=""):
        """Chạy đủ 2 bước xem trước + tạo, trả account_id đã lưu."""
        resp = self.post("/accounts/new", session_cookie, csrf_token, {
            "display_name": name, "notes": notes, "action": "preview"})
        self.assertEqual(resp.status, 200)
        match = re.search(
            r"ID tài khoản sẽ lưu: <strong>([^<]+)</strong>",
            resp.body.decode())
        self.assertIsNotNone(match, resp.body.decode()[:500])
        preview_id = match.group(1)
        resp = self.post("/accounts/new", session_cookie, csrf_token, {
            "display_name": name, "notes": notes, "action": "create",
            "previewed_id": preview_id})
        self.assertEqual(resp.status, 302, resp.body[:300])
        return preview_id


class TestSlugify(unittest.TestCase):
    def test_vietnamese_name_slug(self):
        self.assertEqual(ui_store.slugify_account_id("Muse chính"),
                         "muse-chinh")
        self.assertEqual(ui_store.slugify_account_id("Muse Phụ 2"),
                         "muse-phu-2")

    def test_slug_trims_and_collapses(self):
        self.assertEqual(ui_store.slugify_account_id("  A  B__C!! "),
                         "a-b-c")

    def test_slug_empty_fallback(self):
        self.assertEqual(ui_store.slugify_account_id("!!!"), "tai-khoan")

    def test_slug_max_32_chars(self):
        slug = ui_store.slugify_account_id("a" * 50)
        self.assertEqual(len(slug), 32)
        self.assertTrue(ui_store.ACCOUNT_ID_RE.match(slug))

    def test_unique_suffix(self):
        accounts = {"muse-chinh": {}, "muse-chinh-2": {}}
        self.assertEqual(
            ui_store.unique_account_id(accounts, "muse-chinh"),
            "muse-chinh-3")
        self.assertEqual(ui_store.unique_account_id({}, "muse-chinh"),
                         "muse-chinh")

    def test_unique_suffix_respects_32_chars(self):
        base = "a" * 32
        accounts = {base: {}}
        candidate = ui_store.unique_account_id(accounts, base)
        self.assertTrue(ui_store.ACCOUNT_ID_RE.match(candidate))
        self.assertEqual(len(candidate), 32)
        self.assertTrue(candidate.endswith("-2"))


class TestReadAccounts(unittest.TestCase):
    def test_missing_file_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(ui_store.read_accounts(tmp),
                             {"accounts": {}})

    def test_malformed_entries_dropped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ui-config").mkdir()
            (root / "ui-config" / "accounts.json").write_text(json.dumps({
                "accounts": {
                    "muse-chinh": {"display_name": "Muse chính"},
                    "BAD ID!": {"display_name": "Xấu"},
                    "muse-phu": {"display_name": ""},
                    "muse-ba": "không phải dict",
                }}))
            accounts = ui_store.read_accounts(root)["accounts"]
            self.assertEqual(list(accounts), ["muse-chinh"])


    def test_center_participating_true_survives_rewrite(self):
        # T3-CH-04: doi ten 1 tai khoan KHAC qua modify_accounts (doc ->
        # ghi toan file) khong duoc lam mat co true cua tai khoan con lai.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ui-config").mkdir()
            (root / "ui-config" / "accounts.json").write_text(json.dumps({
                "accounts": {
                    "muse-chinh": {"display_name": "Muse chính",
                                   "center_participating": True},
                    "muse-phu": {"display_name": "Muse phụ",
                                 "center_participating": False},
                }}))
            ui_store.modify_accounts(
                root, lambda data: data["accounts"]["muse-phu"].update(
                    {"display_name": "Muse phụ đổi tên"}))
            stored = json.loads(
                (root / "ui-config" / "accounts.json").read_text())
            self.assertTrue(
                stored["accounts"]["muse-chinh"]["center_participating"])
            self.assertFalse(
                stored["accounts"]["muse-phu"]["center_participating"])
            self.assertTrue(
                ui_store.read_accounts(root)["accounts"]["muse-chinh"][
                    "center_participating"])

    def test_center_participating_false_and_missing_stay_false(self):
        # Co false / vang khong tu sinh true sau khi ghi lai.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ui-config").mkdir()
            (root / "ui-config" / "accounts.json").write_text(json.dumps({
                "accounts": {
                    "muse-phu": {"display_name": "Muse phụ",
                                 "center_participating": False},
                    "muse-ngoai": {"display_name": "Ngoài"},
                }}))
            ui_store.modify_accounts(
                root, lambda data: data["accounts"]["muse-phu"].update(
                    {"display_name": "Muse phụ đổi tên"}))
            stored = json.loads(
                (root / "ui-config" / "accounts.json").read_text())
            self.assertFalse(
                stored["accounts"]["muse-phu"]["center_participating"])
            self.assertFalse(
                stored["accounts"]["muse-ngoai"]["center_participating"])

    def test_center_participating_weird_value_ignored(self):
        # Gia tri la (chuoi/so) thi bo qua -> False, khong crash.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ui-config").mkdir()
            (root / "ui-config" / "accounts.json").write_text(json.dumps({
                "accounts": {
                    "muse-chinh": {"display_name": "Muse chính",
                                   "center_participating": "yes"},
                    "muse-phu": {"display_name": "Muse phụ",
                                 "center_participating": 1},
                }}))
            accounts = ui_store.read_accounts(root)["accounts"]
            self.assertFalse(accounts["muse-chinh"]["center_participating"])
            self.assertFalse(accounts["muse-phu"]["center_participating"])


class TestAccountFlows(AccountsFixture):
    def test_add_form_has_no_password_or_token_field(self):
        cookie, csrf = self.login()
        html = self.get("/accounts/new", cookie).body.decode()
        self.assertIn("Tên gọi", html)
        self.assertNotIn('type="password"', html)
        self.assertNotIn('name="token"', html)
        self.assertNotIn('name="password"', html)

    def test_preview_then_create(self):
        cookie, csrf = self.login()
        account_id = self.create_account(cookie, csrf, "Muse chính",
                                         notes="tài khoản chính")
        self.assertEqual(account_id, "muse-chinh")
        stored = self.read_accounts()["accounts"][account_id]
        self.assertEqual(stored["display_name"], "Muse chính")
        self.assertEqual(stored["notes"], "tài khoản chính")
        self.assertTrue(stored["created_at"])
        actions = [e["action"] for e in self.audit_entries()]
        self.assertIn("account_create", actions)

    def test_create_without_preview_shows_preview(self):
        cookie, csrf = self.login()
        resp = self.post("/accounts/new", cookie, csrf, {
            "display_name": "Muse chính", "action": "create"})
        html = resp.body.decode()
        self.assertEqual(resp.status, 200)
        self.assertIn("ID tài khoản sẽ lưu", html)
        self.assertFalse((self.root / "ui-config" / "accounts.json").exists())

    def test_duplicate_name_gets_suffix(self):
        cookie, csrf = self.login()
        first = self.create_account(cookie, csrf, "Muse chính")
        second = self.create_account(cookie, csrf, "Muse chính")
        self.assertEqual(first, "muse-chinh")
        self.assertEqual(second, "muse-chinh-2")

    def test_rename_keeps_id_and_updates_cards(self):
        cookie, csrf = self.login()
        self.create_account(cookie, csrf, "Muse chính")
        self.write_registry({
            "bot-a": {"bot_id": "bot-a", "platform": "zalo",
                      "display_name": "Bot A", "enabled": True,
                      "paused": False, "owner_account": "muse-chinh"},
        })
        resp = self.post("/accounts/muse-chinh/rename", cookie, csrf,
                         {"display_name": "Muse chính đổi tên"})
        self.assertEqual(resp.status, 302)
        stored = self.read_accounts()["accounts"]
        self.assertEqual(list(stored), ["muse-chinh"])
        self.assertEqual(stored["muse-chinh"]["display_name"],
                         "Muse chính đổi tên")
        html = self.get("/", cookie).body.decode()
        self.assertIn("Tài khoản: Muse chính đổi tên", html)
        actions = [e["action"] for e in self.audit_entries()]
        self.assertIn("account_rename", actions)

    def test_accounts_page_lists_bots_and_links(self):
        cookie, csrf = self.login()
        self.create_account(cookie, csrf, "Muse chính")
        self.write_registry({
            "bot-a": {"bot_id": "bot-a", "platform": "zalo",
                      "display_name": "Bot A", "enabled": True,
                      "paused": False, "owner_account": "muse-chinh"},
        })
        html = self.get("/accounts", cookie).body.decode()
        self.assertIn("Muse chính", html)
        self.assertIn("muse-chinh", html)
        self.assertIn("1 bot", html)
        self.assertIn("/bots/bot-a", html)

    def test_remove_two_step_unassigns_bots(self):
        cookie, csrf = self.login()
        self.create_account(cookie, csrf, "Muse chính")
        self.write_registry({
            "bot-a": {"bot_id": "bot-a", "platform": "zalo",
                      "display_name": "Bot A", "enabled": True,
                      "paused": False, "owner_account": "muse-chinh"},
        })
        resp = self.post("/accounts/muse-chinh/delete", cookie, csrf)
        html = resp.body.decode()
        self.assertIn("bot-a", html)
        self.assertIn("chưa gắn", html)
        # Tài khoản duy nhất: cảnh báo rõ hậu quả.
        self.assertIn("tài khoản duy nhất", html)
        token = re.search(
            r'name="confirm_token" value="([^"]+)"', html).group(1)
        resp = self.post("/accounts/muse-chinh/delete/execute", cookie,
                         csrf, {"confirm_token": token})
        self.assertEqual(resp.status, 200)
        self.assertEqual(self.read_accounts()["accounts"], {})
        entry = self.read_registry()["bots"]["bot-a"]
        self.assertIsNone(entry.get("owner_account"))
        actions = [e["action"] for e in self.audit_entries()]
        self.assertIn("account_remove", actions)
        html = self.get("/", cookie).body.decode()
        self.assertIn("Chưa gắn tài khoản", html)

    def test_remove_does_not_reassign_to_other_account(self):
        cookie, csrf = self.login()
        self.create_account(cookie, csrf, "Muse chính")
        self.create_account(cookie, csrf, "Muse phụ")
        self.write_registry({
            "bot-a": {"bot_id": "bot-a", "platform": "zalo",
                      "display_name": "Bot A", "enabled": True,
                      "paused": False, "owner_account": "muse-chinh"},
        })
        resp = self.post("/accounts/muse-chinh/delete", cookie, csrf)
        token = re.search(
            r'name="confirm_token" value="([^"]+)"',
            resp.body.decode()).group(1)
        self.post("/accounts/muse-chinh/delete/execute", cookie, csrf,
                  {"confirm_token": token})
        entry = self.read_registry()["bots"]["bot-a"]
        self.assertIsNone(entry.get("owner_account"))

    def test_remove_unknown_account_404(self):
        cookie, csrf = self.login()
        resp = self.post("/accounts/khong-co/delete", cookie, csrf)
        self.assertEqual(resp.status, 404)

    def test_remove_with_corrupt_registry_keeps_account(self):
        # NS5: registry hỏng -> từ chối ghi (không rebuild rỗng),
        # không gỡ tài khoản, file registry giữ nguyên từng byte.
        cookie, csrf = self.login()
        self.create_account(cookie, csrf, "Muse chính")
        self.write_registry({
            "bot-a": {"bot_id": "bot-a", "platform": "zalo",
                      "display_name": "Bot A", "enabled": True,
                      "paused": False, "owner_account": "muse-chinh"},
        })
        resp = self.post("/accounts/muse-chinh/delete", cookie, csrf)
        token = re.search(
            r'name="confirm_token" value="([^"]+)"',
            resp.body.decode()).group(1)
        (self.root / "registry.json").write_text("{ hỏng",
                                                 encoding="utf-8")
        resp = self.post("/accounts/muse-chinh/delete/execute", cookie,
                         csrf, {"confirm_token": token})
        self.assertEqual(resp.status, 200)
        self.assertIn("registry.json hỏng", resp.body.decode())
        self.assertIn("muse-chinh", self.read_accounts()["accounts"])
        self.assertEqual(
            (self.root / "registry.json").read_text(encoding="utf-8"),
            "{ hỏng")


class TestOwnerLabelOnBots(AccountsFixture):
    def test_old_bot_without_field_shows_unassigned(self):
        cookie, csrf = self.login()
        html = self.get("/", cookie).body.decode()
        self.assertIn("Chưa gắn tài khoản", html)
        detail = self.get("/bots/bot-a", cookie).body.decode()
        self.assertIn("Chưa gắn tài khoản", detail)

    def test_card_and_detail_show_account_name(self):
        cookie, csrf = self.login()
        self.create_account(cookie, csrf, "Muse chính")
        self.write_registry({
            "bot-a": {"bot_id": "bot-a", "platform": "zalo",
                      "display_name": "Bot A", "enabled": True,
                      "paused": False, "owner_account": "muse-chinh"},
        })
        html = self.get("/", cookie).body.decode()
        self.assertIn("Tài khoản: Muse chính", html)
        detail = self.get("/bots/bot-a", cookie).body.decode()
        self.assertIn("Tài khoản quản lý: Muse chính", detail)
        self.assertIn("/accounts#muse-chinh", detail)

    def test_account_filter_on_dashboard(self):
        cookie, csrf = self.login()
        self.create_account(cookie, csrf, "Muse chính")
        self.create_account(cookie, csrf, "Muse phụ")
        (self.root / "data" / "bot-b").mkdir()
        self.write_config("bot-b", "telegram", "Bot B")
        self.write_state("bot-b", self.now)
        self.write_queue("bot-b", [])
        self.write_registry({
            "bot-a": {"bot_id": "bot-a", "platform": "zalo",
                      "display_name": "Bot A", "enabled": True,
                      "paused": False, "owner_account": "muse-chinh"},
            "bot-b": {"bot_id": "bot-b", "platform": "telegram",
                      "display_name": "Bot B", "enabled": True,
                      "paused": False, "owner_account": "muse-phu"},
        })
        html = self.get("/", cookie,
                        query={"account": ["muse-phu"]}).body.decode()
        self.assertIn("Bot B", html)
        self.assertNotIn("Bot A", html)
        html = self.get("/", cookie).body.decode()
        self.assertIn("Bot A", html)
        self.assertIn("Bot B", html)
        self.assertIn("Tất cả tài khoản", html)

    def test_bot_form_has_owner_field_and_warning(self):
        cookie, csrf = self.login()
        self.create_account(cookie, csrf, "Muse chính")
        html = self.get("/bots/new", cookie).body.decode()
        self.assertIn('name="owner_account"', html)
        self.assertIn("Muse chính", html)
        self.assertIn("Đổi nhãn không tự chuyển bot", html)
        self.assertIn("nút Chuyển bot", html)

    def test_create_bot_with_owner_handoff_has_five_lines(self):
        # Checklist §13 #30 (phần K3): khối đủ 5 dòng khi đã gắn.
        cookie, csrf = self.login()
        self.create_account(cookie, csrf, "Muse chính")
        resp = self.post("/bots/new", cookie, csrf, {
            "bot_id": "bot-moi", "display_name": "Bot Mới",
            "platform": "zalo", "token": "TOKEN-GIA",
            "owner_account": "muse-chinh",
            "allowed_chats": "chat1", "owner_sender_ids": "o1",
            "default_sender_policy": "deny", "group_privacy": "on",
            "bot_kind": "one_to_one"})
        html = resp.body.decode()
        self.assertEqual(resp.status, 200, html[:300])
        self.assertIn("bot-moi", html)
        self.assertIn("8765", html)
        self.assertIn("Queue secret", html)
        self.assertIn("Sync secret", html)
        self.assertIn("muse-chinh", html)
        entry = self.read_registry()["bots"]["bot-moi"]
        self.assertEqual(entry["owner_account"], "muse-chinh")

    def test_create_bot_unassigned_handoff_has_no_label_line(self):
        # Checklist §13 #30 (phần S12): chưa gắn -> không dòng nhãn.
        cookie, csrf = self.login()
        resp = self.post("/bots/new", cookie, csrf, {
            "bot_id": "bot-moi", "display_name": "Bot Mới",
            "platform": "zalo", "token": "TOKEN-GIA",
            "owner_account": "",
            "allowed_chats": "chat1", "owner_sender_ids": "o1",
            "default_sender_policy": "deny", "group_privacy": "on",
            "bot_kind": "one_to_one"})
        html = resp.body.decode()
        self.assertEqual(resp.status, 200, html[:300])
        self.assertNotIn("Nhãn tài khoản (account_id)", html)
        self.assertIn(
            "chưa gắn tài khoản — gắn tài khoản trước khi bàn giao để "
            "nhãn lấy tin đúng", html)
        entry = self.read_registry()["bots"]["bot-moi"]
        self.assertIsNone(entry.get("owner_account"))

    def test_create_bot_unknown_owner_rejected(self):
        cookie, csrf = self.login()
        resp = self.post("/bots/new", cookie, csrf, {
            "bot_id": "bot-moi", "display_name": "Bot Mới",
            "platform": "zalo", "token": "TOKEN-GIA",
            "owner_account": "khong-co",
            "allowed_chats": "chat1", "owner_sender_ids": "o1",
            "default_sender_policy": "deny", "group_privacy": "on",
            "bot_kind": "one_to_one"})
        html = resp.body.decode()
        self.assertIn("không có trong danh sách tài khoản", html)
        self.assertNotIn("bot-moi", self.read_registry()["bots"])

    def test_edit_bot_changes_owner_label_only(self):
        cookie, csrf = self.login()
        self.create_account(cookie, csrf, "Muse chính")
        resp = self.post("/bots/bot-a/edit", cookie, csrf, {
            "display_name": "Bot A", "platform": "zalo",
            "bot_kind": "one_to_one", "owner_account": "muse-chinh",
            "allowed_chats": "chat1", "owner_sender_ids": "o1",
            "default_sender_policy": "deny", "group_privacy": "on"})
        self.assertEqual(resp.status, 302, resp.body[:300])
        entry = self.read_registry()["bots"]["bot-a"]
        self.assertEqual(entry["owner_account"], "muse-chinh")

    def test_edit_form_shows_current_owner_selected(self):
        cookie, csrf = self.login()
        self.create_account(cookie, csrf, "Muse chính")
        self.write_registry({
            "bot-a": {"bot_id": "bot-a", "platform": "zalo",
                      "display_name": "Bot A", "enabled": True,
                      "paused": False, "owner_account": "muse-chinh"},
        })
        html = self.get("/bots/bot-a/edit", cookie).body.decode()
        self.assertIn(
            '<option value="muse-chinh" selected>', html)


if __name__ == "__main__":
    unittest.main()
