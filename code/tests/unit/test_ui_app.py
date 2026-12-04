#!/usr/bin/env python3
"""Test ứng dụng Web UI (pc/ui/ui_app.py) qua UiApp.handle — không cần
socket. Bao phủ: đăng nhập/CSRF/rate-limit, header bảo mật, màn hình
chính, chi tiết, điều khiển, thêm/sửa/xóa bot, thay token, thêm chat,
audit, không rò rỉ secret. unittest, stdlib-only."""

import json
import re
import stat
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import urlencode

from pc.ui import ui_app, ui_auth

PASSWORD = "mat-khau-dai-123"
NOW = time.time()


def _iso(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(epoch))


def _queue_row(seq, epoch, chat_id="chat1", text="xin chào",
               event_id=None, title="Nhóm 1"):
    return {
        "seq": seq,
        "received_at": _iso(epoch),
        "event_id": event_id or ("ev%d" % seq),
        "record": {
            "chat_id": chat_id,
            "chat_title": title,
            "sender_id": "s1",
            "sender_name": "Bạn A",
            "text": text,
            "event_id": event_id or ("ev%d" % seq),
            "received_at": _iso(epoch),
        },
    }


def _reply_row(reply_key, epoch, event_key="bot-a__ev1", status="sent",
               text="trả lời đây"):
    return {
        "reply_key": reply_key,
        "bot_id": "bot-a",
        "chat_id": "chat1",
        "chat_title": None,
        "in_reply_to_event_key": event_key,
        "sent_at": _iso(epoch),
        "status": status,
        "message_id": "m1",
        "kind": "text",
        "text_full": text,
        "caption": None,
        "retry_count": 0,
    }


class AppFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "config").mkdir()
        (self.root / "secrets").mkdir()
        (self.root / "data" / "bot-a").mkdir(parents=True)
        (self.root / "data" / "bot-b").mkdir(parents=True)
        (self.root / "ui-config").mkdir()

        # T3 v0.2.3: mo het node — test cu kiem noi dung, khong kiem mac dinh node (mac dinh that: 7 dong, xem test_ui_center_t3.py).
        (self.root / "ui-config" / "ui_prefs.json").write_text(
            '{"version": 1, "collapsed": {}}', encoding="utf-8")
        now = time.time()
        self.write_registry({
            "bot-a": {"bot_id": "bot-a", "platform": "zalo",
                      "display_name": "Bot A <b>",
                      "enabled": True, "paused": False,
                      "awaiting_muse_sync": False,
                      "token_pending_verification": False},
            "bot-b": {"bot_id": "bot-b", "platform": "telegram",
                      "display_name": "Bot B",
                      "enabled": False, "paused": False,
                      "awaiting_muse_sync": True,
                      "token_pending_verification": False},
        })
        self.write_config("bot-a", "zalo", "Bot A <b>")
        self.write_config("bot-b", "telegram", "Bot B")
        self.write_allowlist("bot-a", ["chat1"])
        self.write_state("bot-a", now)
        self.write_state("bot-b", now)
        self.write_queue("bot-a", [
            _queue_row(1, now - 120, text="Chào bot <script>alert(1)</script>"),
            _queue_row(2, now - 60, text="Hỏi gì đó?"),
        ])
        self.write_replies("bot-a", [_reply_row("d1", now - 30)])
        self.write_fetch_state({"bot-a": {"served_seq": 2},
                                "bot-b": {"served_seq": 0}})
        hashed = ui_auth.hash_password(PASSWORD, n=2 ** 10, r=8, p=1)
        (self.root / "ui-config" / "password.hash").write_text(hashed + "\n")
        (self.root / "ui-config" / "platform_endpoints.json").write_text(
            json.dumps({"zalo": "http://127.0.0.1:9",
                        "telegram": "http://127.0.0.1:9"}))
        (self.root / "secrets" / "bot-a.token").write_text("OLDTOKEN")
        self.unit_calls = []
        self.unit_statuses = {"bot-a": "active", "bot-b": "inactive"}
        self.verify_result = (True, {"id": "999", "name": "Bot",
                                     "username": None})
        self.app = ui_app.UiApp(
            self.root,
            unit_runner=self._fake_runner,
            unit_status_fn=lambda bot_id: self.unit_statuses.get(
                bot_id, "unknown"),
            tailscale_fn=lambda: {"up": True, "ip": "100.64.0.5"},
            log_fn=lambda bot_id, limit=50: [
                "poll ok", "Authorization: Bearer SECRETXYZ"],
            verify_fn=lambda p, u, t: self.verify_result)

    def _fake_runner(self, action, bot_id):
        self.unit_calls.append((action, bot_id))
        return getattr(self, "unit_returncode", 0), "ok"

    # -- fixture writers -------------------------------------------------
    def write_registry(self, bots):
        (self.root / "registry.json").write_text(
            json.dumps({"version": 1, "bots": bots}), encoding="utf-8")

    def read_registry(self):
        return json.loads((self.root / "registry.json").read_text())

    def write_config(self, bot_id, platform, display_name):
        (self.root / "config" / ("%s.json" % bot_id)).write_text(json.dumps({
            "bot_id": bot_id, "platform": platform,
            "display_name": display_name, "bot_kind": "one_to_one",
            "group_privacy": "on", "default_sender_policy": "deny"}))

    def write_allowlist(self, bot_id, chats):
        (self.root / "config" / ("%s.allowlist.json" % bot_id)).write_text(
            json.dumps({"allowed_chats": chats, "owner_sender_ids": ["o1"],
                        "default_sender_policy": "deny"}))

    def write_state(self, bot_id, now, **overrides):
        state = {
            "token_state": "ok", "last_poll_ok": True,
            "last_poll_at": _iso(now - 30), "updated_at": _iso(now - 30),
            "queue_latest_seq": 2, "consec_err": 0,
            "last_error_class": None,
        }
        state.update(overrides)
        (self.root / "data" / bot_id / "state.json").write_text(
            json.dumps(state), encoding="utf-8")

    def write_queue(self, bot_id, rows):
        (self.root / "data" / bot_id / "queue.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
            encoding="utf-8")

    def write_replies(self, bot_id, rows):
        (self.root / "data" / bot_id / "replies.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
            encoding="utf-8")

    def write_fetch_state(self, payload):
        (self.root / "gateway-fetch-state.json").write_text(
            json.dumps(payload), encoding="utf-8")

    # -- request helpers ---------------------------------------------------
    def request(self, method, path, form=None, headers=None, query=None,
                client_ip="127.0.0.1"):
        body = b""
        hdrs = dict(headers or {})
        if form is not None:
            body = urlencode(form).encode("utf-8")
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        return ui_app.Request(method, path, query=query or {}, headers=hdrs,
                              body=body, client_ip=client_ip)

    def login(self, password=PASSWORD, client_ip="127.0.0.1"):
        """Đăng nhập đầy đủ, trả (session_cookie, csrf_token)."""
        resp = self.app.handle(self.request("GET", "/login",
                                            client_ip=client_ip))
        csrf = re.search(rb'name="login_csrf" value="([^"]+)"',
                         resp.body).group(1).decode()
        cookie = resp.headers["Set-Cookie"].split(";")[0]
        resp = self.app.handle(self.request(
            "POST", "/login",
            form={"password": password, "login_csrf": csrf},
            headers={"Cookie": cookie}, client_ip=client_ip))
        self.assertEqual(resp.status, 302, resp.body[:200])
        session_cookie = resp.headers["Set-Cookie"].split(";")[0]
        headers = {"Cookie": session_cookie}
        resp = self.app.handle(self.request("GET", "/", headers=headers,
                                            client_ip=client_ip))
        csrf_token = re.search(rb'name="csrf_token" value="([^"]+)"',
                               resp.body).group(1).decode()
        return session_cookie, csrf_token

    def auth_headers(self, session_cookie):
        return {"Cookie": session_cookie}

    def post(self, path, session_cookie, csrf_token, form=None,
             client_ip="127.0.0.1", extra_headers=None):
        payload = dict(form or {})
        payload["csrf_token"] = csrf_token
        headers = self.auth_headers(session_cookie)
        headers.update(extra_headers or {})
        return self.app.handle(self.request(
            "POST", path, form=payload, headers=headers,
            client_ip=client_ip))

    def get(self, path, session_cookie, query=None, client_ip="127.0.0.1"):
        return self.app.handle(self.request(
            "GET", path, headers=self.auth_headers(session_cookie),
            query=query or {}, client_ip=client_ip))

    def audit_entries(self):
        path = self.root / "ui-config" / "audit.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in
                path.read_text(encoding="utf-8").splitlines() if line.strip()]


class TestLogin(AppFixture):
    def test_unauthenticated_redirects_to_login(self):
        resp = self.app.handle(self.request("GET", "/"))
        self.assertEqual(resp.status, 302)
        self.assertEqual(resp.headers["Location"], "/login")

    def test_unauthenticated_fragment_is_401(self):
        resp = self.app.handle(self.request("GET", "/fragments/dashboard"))
        self.assertEqual(resp.status, 401)

    def test_login_page_sets_login_csrf_cookie(self):
        resp = self.app.handle(self.request("GET", "/login"))
        self.assertEqual(resp.status, 200)
        cookie = resp.headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertIn("Max-Age=600", cookie)
        self.assertIn("Path=/login", cookie)
        self.assertIn(b'name="login_csrf"', resp.body)

    def test_wrong_password_no_session(self):
        resp = self.app.handle(self.request("GET", "/login"))
        csrf = re.search(rb'name="login_csrf" value="([^"]+)"',
                         resp.body).group(1).decode()
        cookie = resp.headers["Set-Cookie"].split(";")[0]
        resp = self.app.handle(self.request(
            "POST", "/login", form={"password": "sai", "login_csrf": csrf},
            headers={"Cookie": cookie}))
        self.assertEqual(resp.status, 200)
        self.assertIn("chưa đúng", resp.body.decode())
        self.assertNotIn("multibot_session", resp.headers.get("Set-Cookie", ""))

    def test_login_without_csrf_rejected(self):
        resp = self.app.handle(self.request(
            "POST", "/login", form={"password": PASSWORD}))
        self.assertEqual(resp.status, 403)

    def test_login_csrf_mismatch_rejected(self):
        resp = self.app.handle(self.request("GET", "/login"))
        cookie = resp.headers["Set-Cookie"].split(";")[0]
        resp = self.app.handle(self.request(
            "POST", "/login",
            form={"password": PASSWORD, "login_csrf": "không khớp"},
            headers={"Cookie": cookie}))
        self.assertEqual(resp.status, 403)

    def test_login_cross_site_origin_rejected(self):
        resp = self.app.handle(self.request("GET", "/login"))
        csrf = re.search(rb'name="login_csrf" value="([^"]+)"',
                         resp.body).group(1).decode()
        cookie = resp.headers["Set-Cookie"].split(";")[0]
        resp = self.app.handle(self.request(
            "POST", "/login",
            form={"password": PASSWORD, "login_csrf": csrf},
            headers={"Cookie": cookie, "Host": "localhost:8787",
                     "Origin": "https://evil.example"}))
        self.assertEqual(resp.status, 403)

    def test_login_cross_site_fetch_metadata_rejected(self):
        resp = self.app.handle(self.request("GET", "/login"))
        csrf = re.search(rb'name="login_csrf" value="([^"]+)"',
                         resp.body).group(1).decode()
        cookie = resp.headers["Set-Cookie"].split(";")[0]
        resp = self.app.handle(self.request(
            "POST", "/login",
            form={"password": PASSWORD, "login_csrf": csrf},
            headers={"Cookie": cookie, "Sec-Fetch-Site": "cross-site"}))
        self.assertEqual(resp.status, 403)

    def test_login_success_sets_secure_session_cookie(self):
        resp = self.app.handle(self.request("GET", "/login"))
        csrf = re.search(rb'name="login_csrf" value="([^"]+)"',
                         resp.body).group(1).decode()
        cookie = resp.headers["Set-Cookie"].split(";")[0]
        resp = self.app.handle(self.request(
            "POST", "/login",
            form={"password": PASSWORD, "login_csrf": csrf},
            headers={"Cookie": cookie}))
        self.assertEqual(resp.status, 302)
        set_cookie = resp.headers["Set-Cookie"]
        self.assertIn("HttpOnly", set_cookie)
        self.assertIn("Secure", set_cookie)
        self.assertIn("SameSite=Strict", set_cookie)

    def test_login_rate_limit_429_after_five_failures(self):
        for _ in range(5):
            resp = self.app.handle(self.request("GET", "/login"))
            csrf = re.search(rb'name="login_csrf" value="([^"]+)"',
                             resp.body).group(1).decode()
            cookie = resp.headers["Set-Cookie"].split(";")[0]
            resp = self.app.handle(self.request(
                "POST", "/login",
                form={"password": "sai", "login_csrf": csrf},
                headers={"Cookie": cookie}))
            self.assertEqual(resp.status, 200)
        resp = self.app.handle(self.request("GET", "/login"))
        csrf = re.search(rb'name="login_csrf" value="([^"]+)"',
                         resp.body).group(1).decode()
        cookie = resp.headers["Set-Cookie"].split(";")[0]
        resp = self.app.handle(self.request(
            "POST", "/login",
            form={"password": PASSWORD, "login_csrf": csrf},
            headers={"Cookie": cookie}))
        self.assertEqual(resp.status, 429)

    def test_logout_revokes_session(self):
        session_cookie, csrf = self.login()
        resp = self.post("/logout", session_cookie, csrf)
        self.assertEqual(resp.status, 302)
        self.assertEqual(resp.headers["Location"], "/login")
        self.assertIn("Max-Age=0", resp.headers["Set-Cookie"])
        resp = self.get("/", session_cookie)
        self.assertEqual(resp.status, 302)

    def test_logout_get_is_405(self):
        session_cookie, _ = self.login()
        resp = self.get("/logout", session_cookie)
        # GET /logout đi qua _handle_logout -> 405 (không đổi trạng thái).
        self.assertEqual(resp.status, 405)


class TestSecurityHeaders(AppFixture):
    def test_all_responses_carry_security_headers(self):
        session_cookie, csrf = self.login()
        responses = [
            self.app.handle(self.request("GET", "/login")),
            self.get("/", session_cookie),
            self.get("/fragments/dashboard", session_cookie),
            self.get("/bots/khong-co", session_cookie),
            self.get("/static/app.css", session_cookie),
        ]
        for resp in responses:
            self.assertIn("Content-Security-Policy", resp.headers)
            self.assertIn("default-src 'self'", resp.headers[
                "Content-Security-Policy"])
            self.assertIn("frame-ancestors 'none'", resp.headers[
                "Content-Security-Policy"])
            self.assertEqual(resp.headers["X-Content-Type-Options"],
                             "nosniff")
            self.assertEqual(resp.headers["Referrer-Policy"], "no-referrer")
            self.assertEqual(resp.headers["X-Frame-Options"], "DENY")

    def test_static_assets_without_auth(self):
        resp = self.app.handle(self.request("GET", "/static/app.css"))
        self.assertEqual(resp.status, 200)
        self.assertIn("text/css", resp.headers["Content-Type"])
        resp = self.app.handle(self.request("GET", "/static/app.js"))
        self.assertEqual(resp.status, 200)
        self.assertIn("javascript", resp.headers["Content-Type"])

    def test_security_headers_include_no_store(self):
        # 2.25 (21/11): moi response UI (trang chi tiet bot — UI4 toan
        # van tin nhan; trang trung tam co khoi K3; trang dang nhap)
        # deu co Cache-Control: no-store + Pragma: no-cache.
        session_cookie, _ = self.login()
        responses = [
            self.app.handle(self.request("GET", "/login")),
            self.get("/bots/bot-a", session_cookie),
            self.get("/", session_cookie, query={"tab": ["center"]}),
        ]
        for resp in responses:
            self.assertEqual(resp.status, 200, resp.body[:200])
            self.assertEqual(resp.headers.get("Cache-Control"), "no-store")
            self.assertEqual(resp.headers.get("Pragma"), "no-cache")

    def test_favicon_cache_unchanged(self):
        # 2.25 (21/11): favicon giu nguyen cache rieng (setdefault
        # giu ngoai le) — khong bi no-store de.
        resp = self.app.handle(self.request("GET", "/favicon.ico"))
        self.assertEqual(resp.headers.get("Cache-Control"),
                         "public, max-age=604800")

    def test_static_unknown_is_404_for_authed_user(self):
        session_cookie, _ = self.login()
        resp = self.get("/static/other.css", session_cookie)
        self.assertEqual(resp.status, 404)


class TestDashboard(AppFixture):
    def test_dashboard_shows_bots_and_escapes_xss(self):
        session_cookie, _ = self.login()
        resp = self.get("/", session_cookie)
        html = resp.body.decode()
        self.assertEqual(resp.status, 200)
        self.assertIn("Bot A &lt;b&gt;", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("Bot B", html)
        self.assertIn("Tồn ước lượng", html)
        self.assertIn("100.64.0.5", html)

    def test_dashboard_fragment_has_no_layout(self):
        session_cookie, _ = self.login()
        resp = self.get("/fragments/dashboard", session_cookie)
        html = resp.body.decode()
        self.assertEqual(resp.status, 200)
        self.assertNotIn("<html", html)
        self.assertIn("Bot A", html)

    def test_unseen_alert_banner_clears_after_detail_view(self):
        now = time.time()
        self.write_state("bot-a", now, updated_at=_iso(now - 2000),
                         last_poll_at=_iso(now - 2000))
        session_cookie, _ = self.login()
        resp = self.get("/", session_cookie)
        self.assertIn("cảnh báo chưa xem", resp.body.decode())
        resp = self.get("/bots/bot-a", session_cookie)
        self.assertEqual(resp.status, 200)
        # bot-b còn cảnh báo "chờ đồng bộ" chưa xem -> banner vẫn còn.
        resp = self.get("/", session_cookie)
        self.assertIn("1 cảnh báo chưa xem", resp.body.decode())
        resp = self.get("/bots/bot-b", session_cookie)
        self.assertEqual(resp.status, 200)
        resp = self.get("/", session_cookie)
        self.assertNotIn("cảnh báo chưa xem", resp.body.decode())

    def test_enable_button_locked_for_awaiting_sync(self):
        session_cookie, _ = self.login()
        resp = self.get("/", session_cookie)
        html = resp.body.decode()
        self.assertIn("Chờ đồng bộ về Muse", html)


class TestDetail(AppFixture):
    def test_detail_shows_both_directions(self):
        session_cookie, _ = self.login()
        resp = self.get("/bots/bot-a", session_cookie)
        html = resp.body.decode()
        self.assertEqual(resp.status, 200)
        self.assertIn("Hỏi gì đó?", html)
        self.assertIn("trả lời đây", html)
        self.assertIn("Đồng bộ trả lời", html)

    def test_detail_g3a_notice_and_no_reply_status(self):
        (self.root / "data" / "bot-a" / "replies.jsonl").unlink()
        session_cookie, _ = self.login()
        resp = self.get("/bots/bot-a", session_cookie)
        html = resp.body.decode()
        self.assertIn("chỉ hiện tin nhắn gửi tới bot", html)
        self.assertIn("Muse đã lấy", html)
        self.assertNotIn("trả lời đây", html)
        self.assertNotIn("Đã gửi", html)

    def test_detail_unknown_bot_404(self):
        session_cookie, _ = self.login()
        resp = self.get("/bots/khong-co", session_cookie)
        self.assertEqual(resp.status, 404)

    def test_detail_bad_bot_id_404(self):
        session_cookie, _ = self.login()
        resp = self.get("/bots/BAD_ID", session_cookie)
        self.assertEqual(resp.status, 404)

    def test_log_fragment_redacts_secrets(self):
        session_cookie, _ = self.login()
        resp = self.get("/fragments/log", session_cookie,
                        query={"bot": ["bot-a"]})
        html = resp.body.decode()
        self.assertEqual(resp.status, 200)
        self.assertNotIn("SECRETXYZ", html)
        self.assertIn("[REDACTED]", html)

    def test_history_fragment_pagination(self):
        session_cookie, _ = self.login()
        resp = self.get("/fragments/history", session_cookie,
                        query={"bot": ["bot-a"], "page": ["1"]})
        self.assertEqual(resp.status, 200)
        self.assertIn("Hỏi gì đó?", resp.body.decode())

    def test_detail_shows_add_chat_button_for_unknown_chat(self):
        now = time.time()
        rows = [_queue_row(3, now - 10, chat_id="chat-lạ-999",
                           text="tin từ chat lạ")]
        (self.root / "data" / "bot-a" / "queue.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
            encoding="utf-8")
        session_cookie, _ = self.login()
        resp = self.get("/bots/bot-a", session_cookie)
        html = resp.body.decode()
        self.assertIn("Thêm chat này vào danh sách cho phép", html)
        self.assertNotIn("chat-lạ-999", html)

    def test_detail_page_shows_attach_button_when_unlabelled(self):
        # G1 (21/11): bot chua gan -> trang chi tiet co nut "Gan bot
        # vao tai khoan" dan toi form Sua bot.
        session_cookie, _ = self.login()
        resp = self.get("/bots/bot-a", session_cookie)
        html = resp.body.decode()
        self.assertEqual(resp.status, 200)
        self.assertIn("Gắn bot vào tài khoản", html)
        self.assertIn("/bots/bot-a/edit", html)

    def test_detail_page_hides_transfer_link_when_unlabelled(self):
        # G1 (21/11, N-03): bot chua gan -> khong con link "Chuyen
        # bot" (nut "Gan bot" da thay cho no).
        session_cookie, _ = self.login()
        resp = self.get("/bots/bot-a", session_cookie)
        html = resp.body.decode()
        self.assertNotIn("Chuyển bot sang tài khoản khác", html)
        self.assertNotIn("/bots/bot-a/transfer", html)

    def test_detail_page_hides_attach_button_when_labelled(self):
        # G1 (21/11): bot da gan -> khong co nut "Gan bot", link
        # "Chuyen bot" hien nhu cu.
        registry = self.read_registry()
        registry["bots"]["bot-a"]["owner_account"] = "tai-khoan-x"
        self.write_registry(registry["bots"])
        session_cookie, _ = self.login()
        resp = self.get("/bots/bot-a", session_cookie)
        html = resp.body.decode()
        self.assertNotIn("Gắn bot vào tài khoản", html)
        self.assertIn("Chuyển bot sang tài khoản khác", html)


class TestControl(AppFixture):
    def _confirm(self, session_cookie, csrf, bot_id, action):
        resp = self.post("/bots/%s/control" % bot_id, session_cookie, csrf,
                         form={"action": action})
        self.assertEqual(resp.status, 200, resp.body[:200])
        match = re.search(rb'name="confirm_token" value="([^"]+)"',
                          resp.body)
        self.assertIsNotNone(match, resp.body[:300])
        return match.group(1).decode(), resp.body.decode()

    def _execute(self, session_cookie, csrf, bot_id, confirm_token):
        return self.post("/bots/%s/control/execute" % bot_id,
                         session_cookie, csrf,
                         form={"confirm_token": confirm_token})

    def test_control_without_csrf_403(self):
        session_cookie, _ = self.login()
        resp = self.app.handle(self.request(
            "POST", "/bots/bot-a/control", form={"action": "pause"},
            headers=self.auth_headers(session_cookie)))
        self.assertEqual(resp.status, 403)

    def test_control_wrong_csrf_403(self):
        session_cookie, _ = self.login()
        resp = self.post("/bots/bot-a/control", session_cookie, "sai",
                         form={"action": "pause"})
        self.assertEqual(resp.status, 403)

    def test_control_get_405(self):
        session_cookie, _ = self.login()
        resp = self.get("/bots/bot-a/control", session_cookie)
        self.assertEqual(resp.status, 405)

    def test_control_bad_action_404(self):
        session_cookie, csrf = self.login()
        resp = self.post("/bots/bot-a/control", session_cookie, csrf,
                         form={"action": "nổ tung"})
        self.assertEqual(resp.status, 404)

    def test_disable_confirm_shows_zalo_consequence(self):
        session_cookie, csrf = self.login()
        _, html = self._confirm(session_cookie, csrf, "bot-a", "disable")
        self.assertIn("MẤT", html)
        self.assertIn("Zalo", html)

    def test_disable_confirm_shows_telegram_consequence(self):
        session_cookie, csrf = self.login()
        _, html = self._confirm(session_cookie, csrf, "bot-b", "disable")
        self.assertIn("24 giờ", html)
        self.assertNotIn("MẤT", html)

    def test_pause_execute_registry_only_no_systemctl(self):
        session_cookie, csrf = self.login()
        token, _ = self._confirm(session_cookie, csrf, "bot-a", "pause")
        resp = self._execute(session_cookie, csrf, "bot-a", token)
        self.assertEqual(resp.status, 200)
        self.assertIn("Đã tạm dừng", resp.body.decode())
        self.assertTrue(self.read_registry()["bots"]["bot-a"]["paused"])
        self.assertEqual(self.unit_calls, [])
        entries = self.audit_entries()
        self.assertEqual(entries[-1]["action"], "control_pause")
        self.assertEqual(entries[-1]["result"], "ok")
        self.assertEqual(entries[-1]["before"]["paused"], False)
        self.assertEqual(entries[-1]["after"]["paused"], True)

    def test_resume_execute(self):
        registry = self.read_registry()
        registry["bots"]["bot-a"]["paused"] = True
        self.write_registry(registry["bots"])
        session_cookie, csrf = self.login()
        token, _ = self._confirm(session_cookie, csrf, "bot-a", "resume")
        resp = self._execute(session_cookie, csrf, "bot-a", token)
        self.assertIn("Đã bật lại", resp.body.decode())
        self.assertFalse(self.read_registry()["bots"]["bot-a"]["paused"])

    def test_enable_without_allowlist_blocked(self):
        (self.root / "config" / "bot-b.allowlist.json").unlink(
            missing_ok=True)
        registry = self.read_registry()
        registry["bots"]["bot-b"]["awaiting_muse_sync"] = False
        self.write_registry(registry["bots"])
        session_cookie, csrf = self.login()
        token, _ = self._confirm(session_cookie, csrf, "bot-b", "enable")
        resp = self._execute(session_cookie, csrf, "bot-b", token)
        self.assertIn("Chưa bật được", resp.body.decode())
        self.assertIn("D5", resp.body.decode())
        self.assertEqual(self.unit_calls, [])

    def test_enable_awaiting_sync_blocked(self):
        self.write_allowlist("bot-b", ["chat9"])
        session_cookie, csrf = self.login()
        token, _ = self._confirm(session_cookie, csrf, "bot-b", "enable")
        resp = self._execute(session_cookie, csrf, "bot-b", token)
        self.assertIn("đang chờ đồng bộ về Muse", resp.body.decode())
        self.assertEqual(self.unit_calls, [])

    def test_enable_success_calls_systemctl_and_updates_registry(self):
        registry = self.read_registry()
        registry["bots"]["bot-b"]["awaiting_muse_sync"] = False
        self.write_registry(registry["bots"])
        self.write_allowlist("bot-b", ["chat9"])
        session_cookie, csrf = self.login()
        token, _ = self._confirm(session_cookie, csrf, "bot-b", "enable")
        resp = self._execute(session_cookie, csrf, "bot-b", token)
        self.assertIn("Đã bật bot", resp.body.decode())
        self.assertIn("đang dừng", resp.body.decode())
        self.assertEqual(self.unit_calls, [("enable", "bot-b")])
        self.assertTrue(self.read_registry()["bots"]["bot-b"]["enabled"])

    def test_disable_success(self):
        session_cookie, csrf = self.login()
        token, _ = self._confirm(session_cookie, csrf, "bot-a", "disable")
        resp = self._execute(session_cookie, csrf, "bot-a", token)
        self.assertIn("Đã tắt bot", resp.body.decode())
        self.assertEqual(self.unit_calls, [("disable", "bot-a")])
        self.assertFalse(self.read_registry()["bots"]["bot-a"]["enabled"])

    def test_restart_success(self):
        session_cookie, csrf = self.login()
        token, _ = self._confirm(session_cookie, csrf, "bot-a", "restart")
        resp = self._execute(session_cookie, csrf, "bot-a", token)
        self.assertIn("khởi động lại", resp.body.decode().lower())
        self.assertEqual(self.unit_calls, [("restart", "bot-a")])

    def test_disable_idempotent_no_systemctl(self):
        registry = self.read_registry()
        registry["bots"]["bot-a"]["enabled"] = False
        self.write_registry(registry["bots"])
        session_cookie, csrf = self.login()
        token, _ = self._confirm(session_cookie, csrf, "bot-a", "disable")
        resp = self._execute(session_cookie, csrf, "bot-a", token)
        self.assertIn("đã tắt rồi", resp.body.decode())
        self.assertEqual(self.unit_calls, [])

    def test_confirm_token_single_use(self):
        session_cookie, csrf = self.login()
        token, _ = self._confirm(session_cookie, csrf, "bot-a", "pause")
        first = self._execute(session_cookie, csrf, "bot-a", token)
        self.assertEqual(first.status, 200)
        second = self._execute(session_cookie, csrf, "bot-a", token)
        self.assertEqual(second.status, 403)

    def test_confirm_token_expired(self):
        session_cookie, csrf = self.login()
        token, _ = self._confirm(session_cookie, csrf, "bot-a", "pause")
        self.app._confirm_tokens[token]["expires_at"] = time.time() - 1
        resp = self._execute(session_cookie, csrf, "bot-a", token)
        self.assertEqual(resp.status, 403)

    def test_confirm_token_bound_to_session(self):
        cookie_a, csrf_a = self.login(client_ip="10.0.0.1")
        cookie_b, csrf_b = self.login(client_ip="10.0.0.2")
        token, _ = self._confirm(cookie_a, csrf_a, "bot-a", "pause")
        resp = self._execute(cookie_b, csrf_b, "bot-a", token)
        self.assertEqual(resp.status, 403)
        self.assertFalse(self.read_registry()["bots"]["bot-a"]["paused"])

    def test_systemctl_failure_keeps_registry_and_audits(self):
        self.unit_returncode = 1
        session_cookie, csrf = self.login()
        token, _ = self._confirm(session_cookie, csrf, "bot-a", "disable")
        resp = self._execute(session_cookie, csrf, "bot-a", token)
        self.assertIn("Không tắt được", resp.body.decode())
        self.assertTrue(self.read_registry()["bots"]["bot-a"]["enabled"])
        entries = self.audit_entries()
        self.assertEqual(entries[-1]["action"], "control_disable")
        self.assertEqual(entries[-1]["result"], "failed")

    def test_origin_check_blocks_control_post(self):
        session_cookie, csrf = self.login()
        resp = self.post("/bots/bot-a/control", session_cookie, csrf,
                         form={"action": "pause"},
                         extra_headers={"Host": "localhost:8787",
                                        "Origin": "https://evil.example"})
        self.assertEqual(resp.status, 403)


class TestAddBot(AppFixture):
    def _new_bot_form(self, csrf, **overrides):
        form = {
            "bot_id": "bot-c", "display_name": "Bot C",
            "platform": "zalo", "token": "FAKETOKEN123",
            "bot_kind": "one_to_one", "allowed_chats": "chat9",
            "owner_sender_ids": "o9", "default_sender_policy": "deny",
            "group_privacy": "on",
        }
        form.update(overrides)
        return form

    def test_new_form_has_empty_token_field(self):
        session_cookie, _ = self.login()
        resp = self.get("/bots/new", session_cookie)
        html = resp.body.decode()
        self.assertEqual(resp.status, 200)
        self.assertIn('name="token"', html)
        self.assertNotIn("FAKETOKEN", html)

    def test_new_bad_bot_id_rejected_nothing_written(self):
        session_cookie, csrf = self.login()
        resp = self.post("/bots/new", session_cookie, csrf,
                         form=self._new_bot_form(csrf, bot_id="Bad_ID"))
        self.assertIn("ID bot", resp.body.decode())
        self.assertFalse((self.root / "secrets" / "Bad_ID.token").exists())
        self.assertNotIn("Bad_ID", self.read_registry()["bots"])

    def test_new_duplicate_bot_id_rejected(self):
        session_cookie, csrf = self.login()
        resp = self.post("/bots/new", session_cookie, csrf,
                         form=self._new_bot_form(csrf, bot_id="bot-a"))
        self.assertIn("đã tồn tại", resp.body.decode())

    def test_new_verify_failure_nothing_written(self):
        self.verify_result = (False, {"error_code": 401})
        session_cookie, csrf = self.login()
        resp = self.post("/bots/new", session_cookie, csrf,
                         form=self._new_bot_form(csrf))
        self.assertIn("Token không đúng", resp.body.decode())
        self.assertFalse((self.root / "secrets" / "bot-c.token").exists())
        self.assertNotIn("bot-c", self.read_registry()["bots"])

    def test_new_missing_endpoints_nothing_written(self):
        (self.root / "ui-config" / "platform_endpoints.json").unlink()
        session_cookie, csrf = self.login()
        resp = self.post("/bots/new", session_cookie, csrf,
                         form=self._new_bot_form(csrf))
        self.assertIn("chưa cấu hình", resp.body.decode().lower())
        self.assertFalse((self.root / "secrets" / "bot-c.token").exists())

    def test_new_success_handoff_once_and_files(self):
        session_cookie, csrf = self.login()
        resp = self.post("/bots/new", session_cookie, csrf,
                         form=self._new_bot_form(csrf))
        html = resp.body.decode()
        self.assertEqual(resp.status, 200)
        self.assertIn("bàn giao", html.lower())
        self.assertIn("bot-c", html)
        self.assertIn("8765", html)
        self.assertIn("8766", html)
        for suffix in ("token", "queue_secret", "sync_secret"):
            path = self.root / "secrets" / ("bot-c.%s" % suffix)
            self.assertTrue(path.is_file(), suffix)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600, suffix)
        self.assertEqual(
            (self.root / "secrets" / "bot-c.token").read_text(), "FAKETOKEN123")
        entry = self.read_registry()["bots"]["bot-c"]
        self.assertFalse(entry["enabled"])
        self.assertTrue(entry["awaiting_muse_sync"])
        allowlist = json.loads(
            (self.root / "config" / "bot-c.allowlist.json").read_text())
        self.assertEqual(allowlist["allowed_chats"], ["chat9"])
        entries = self.audit_entries()
        self.assertEqual(entries[-1]["action"], "bot_create")
        self.assertNotIn("FAKETOKEN123", json.dumps(entries))
        # Secret bàn giao chỉ hiện trong response này, không ở trang GET.
        queue_secret = (self.root / "secrets" / "bot-c.queue_secret").read_text().strip()
        self.assertIn(queue_secret, html)
        resp = self.get("/", session_cookie)
        self.assertNotIn(queue_secret, resp.body.decode())
        self.assertNotIn("FAKETOKEN123", resp.body.decode())
        resp = self.get("/bots/bot-c", session_cookie)
        self.assertNotIn(queue_secret, resp.body.decode())
        self.assertNotIn("FAKETOKEN123", resp.body.decode())

    def test_new_duplicate_platform_id_rejected(self):
        (self.root / "data" / "bot-a" / "capability.json").write_text(
            json.dumps({"result": {"id": "999"}}))
        session_cookie, csrf = self.login()
        resp = self.post("/bots/new", session_cookie, csrf,
                         form=self._new_bot_form(csrf))
        self.assertIn("đã có trên hệ thống", resp.body.decode())
        self.assertFalse((self.root / "secrets" / "bot-c.token").exists())

    def test_new_empty_allowlist_no_file_enable_locked(self):
        session_cookie, csrf = self.login()
        resp = self.post("/bots/new", session_cookie, csrf,
                         form=self._new_bot_form(
                             csrf, allowed_chats="", owner_sender_ids=""))
        self.assertEqual(resp.status, 200)
        self.assertFalse(
            (self.root / "config" / "bot-c.allowlist.json").exists())
        resp = self.get("/bots/bot-c", session_cookie)
        self.assertIn("Chưa bật được", resp.body.decode())


class TestEditBot(AppFixture):
    def test_edit_form_prefilled_no_token_field(self):
        session_cookie, _ = self.login()
        resp = self.get("/bots/bot-a/edit", session_cookie)
        html = resp.body.decode()
        self.assertEqual(resp.status, 200)
        self.assertIn("Bot A &lt;b&gt;", html)
        self.assertIn("chat1", html)
        self.assertNotIn('name="token"', html)

    def test_edit_platform_change_rejected(self):
        session_cookie, csrf = self.login()
        resp = self.post("/bots/bot-a/edit", session_cookie, csrf, form={
            "display_name": "Bot A", "platform": "telegram",
            "bot_kind": "one_to_one", "allowed_chats": "chat1",
            "owner_sender_ids": "o1", "default_sender_policy": "deny",
            "group_privacy": "on"})
        self.assertIn("Không đổi được nền tảng", resp.body.decode())

    def test_edit_saves_and_redirects(self):
        session_cookie, csrf = self.login()
        resp = self.post("/bots/bot-a/edit", session_cookie, csrf, form={
            "display_name": "Bot A Mới", "platform": "zalo",
            "bot_kind": "group", "allowed_chats": "chat1\nchat2",
            "owner_sender_ids": "o1", "default_sender_policy": "allow",
            "group_privacy": "off"})
        self.assertEqual(resp.status, 302)
        self.assertEqual(resp.headers["Location"], "/bots/bot-a")
        config = json.loads(
            (self.root / "config" / "bot-a.json").read_text())
        self.assertEqual(config["display_name"], "Bot A Mới")
        self.assertEqual(config["bot_kind"], "group")
        allowlist = json.loads(
            (self.root / "config" / "bot-a.allowlist.json").read_text())
        self.assertEqual(allowlist["allowed_chats"], ["chat1", "chat2"])
        self.assertEqual(self.read_registry()["bots"]["bot-a"][
            "display_name"], "Bot A Mới")
        entries = self.audit_entries()
        self.assertEqual(entries[-1]["action"], "bot_edit")

    def test_edit_clearing_allowlist_removes_file(self):
        session_cookie, csrf = self.login()
        resp = self.post("/bots/bot-a/edit", session_cookie, csrf, form={
            "display_name": "Bot A", "platform": "zalo",
            "bot_kind": "one_to_one", "allowed_chats": "",
            "owner_sender_ids": "", "default_sender_policy": "deny",
            "group_privacy": "on"})
        self.assertEqual(resp.status, 302)
        self.assertFalse(
            (self.root / "config" / "bot-a.allowlist.json").exists())


class TestReplaceToken(AppFixture):
    def test_replace_form_renders(self):
        session_cookie, _ = self.login()
        resp = self.get("/bots/bot-a/replace-token", session_cookie)
        self.assertEqual(resp.status, 200)
        self.assertIn("Token mới", resp.body.decode())

    def test_replace_mismatch_keeps_old_token(self):
        session_cookie, csrf = self.login()
        resp = self.post("/bots/bot-a/replace-token", session_cookie, csrf,
                         form={"token1": "AAA", "token2": "BBB",
                               "confirm": "yes"})
        self.assertIn("không khớp", resp.body.decode())
        self.assertEqual(
            (self.root / "secrets" / "bot-a.token").read_text(), "OLDTOKEN")

    def test_replace_missing_endpoints_keeps_old_token(self):
        # C1 (hồi quy): nhánh lỗi thiếu endpoints không được crash
        # (NameError `accounts` cũ) — trả 200 + thông báo thân thiện
        # + token cũ nguyên.
        (self.root / "ui-config" / "platform_endpoints.json").unlink()
        session_cookie, csrf = self.login()
        resp = self.post("/bots/bot-a/replace-token", session_cookie, csrf,
                         form={"token1": "NEWTOKEN", "token2": "NEWTOKEN",
                               "confirm": "yes"})
        self.assertEqual(resp.status, 200)
        self.assertIn("Chưa cấu hình địa chỉ API", resp.body.decode())
        self.assertEqual(
            (self.root / "secrets" / "bot-a.token").read_text(), "OLDTOKEN")

    def test_replace_without_checkbox_rejected(self):
        session_cookie, csrf = self.login()
        resp = self.post("/bots/bot-a/replace-token", session_cookie, csrf,
                         form={"token1": "AAA", "token2": "AAA"})
        self.assertIn("tick xác nhận", resp.body.decode())

    def test_replace_verify_failure_keeps_old_token(self):
        self.verify_result = (False, {"error_code": 401})
        session_cookie, csrf = self.login()
        resp = self.post("/bots/bot-a/replace-token", session_cookie, csrf,
                         form={"token1": "BAD", "token2": "BAD",
                               "confirm": "yes"})
        self.assertIn("Token cũ vẫn nguyên", resp.body.decode())
        self.assertEqual(
            (self.root / "secrets" / "bot-a.token").read_text(), "OLDTOKEN")

    def test_replace_success_pending_then_confirm_vault(self):
        session_cookie, csrf = self.login()
        resp = self.post("/bots/bot-a/replace-token", session_cookie, csrf,
                         form={"token1": "NEWTOKEN", "token2": "NEWTOKEN",
                               "confirm": "yes"})
        html = resp.body.decode()
        self.assertEqual(resp.status, 200)
        self.assertIn("Chờ xác minh 2 đầu", html)
        self.assertNotIn("NEWTOKEN", html)
        self.assertEqual(
            (self.root / "secrets" / "bot-a.token").read_text(), "NEWTOKEN")
        self.assertTrue(self.read_registry()["bots"]["bot-a"][
            "token_pending_verification"])
        resp = self.post("/bots/bot-a/confirm-vault", session_cookie, csrf)
        self.assertEqual(resp.status, 302)
        self.assertFalse(self.read_registry()["bots"]["bot-a"][
            "token_pending_verification"])
        actions = [e["action"] for e in self.audit_entries()]
        self.assertIn("token_replace", actions)
        self.assertIn("token_vault_confirmed", actions)

    def test_replace_duplicate_of_other_bot_rejected(self):
        (self.root / "data" / "bot-b" / "capability.json").write_text(
            json.dumps({"result": {"id": "999"}}))
        registry = self.read_registry()
        registry["bots"]["bot-b"]["platform"] = "zalo"
        self.write_registry(registry["bots"])
        session_cookie, csrf = self.login()
        resp = self.post("/bots/bot-a/replace-token", session_cookie, csrf,
                         form={"token1": "NEWTOKEN", "token2": "NEWTOKEN",
                               "confirm": "yes"})
        self.assertIn("bot khác", resp.body.decode())
        self.assertEqual(
            (self.root / "secrets" / "bot-a.token").read_text(), "OLDTOKEN")


class TestDeleteBot(AppFixture):
    def test_delete_get_is_405(self):
        session_cookie, _ = self.login()
        resp = self.get("/bots/bot-a/delete", session_cookie)
        self.assertEqual(resp.status, 405)

    def test_delete_confirm_shows_name_and_consequences(self):
        session_cookie, csrf = self.login()
        resp = self.post("/bots/bot-a/delete", session_cookie, csrf)
        html = resp.body.decode()
        self.assertEqual(resp.status, 200)
        self.assertIn("Bot A", html)
        self.assertIn("XÓA file token", html)
        self.assertIn("GIỮ LẠI", html)

    def test_delete_execute_removes_registry_and_secrets_keeps_data(self):
        (self.root / "secrets" / "bot-a.queue_secret").write_text("QS")
        (self.root / "secrets" / "bot-a.sync_secret").write_text("SS")
        session_cookie, csrf = self.login()
        resp = self.post("/bots/bot-a/delete", session_cookie, csrf)
        token = re.search(rb'name="confirm_token" value="([^"]+)"',
                          resp.body).group(1).decode()
        resp = self.post("/bots/bot-a/delete/execute", session_cookie, csrf,
                         form={"confirm_token": token})
        self.assertEqual(resp.status, 200)
        self.assertIn("Đã xóa bot", resp.body.decode())
        self.assertNotIn("bot-a", self.read_registry()["bots"])
        for suffix in ("token", "queue_secret", "sync_secret"):
            self.assertFalse(
                (self.root / "secrets" / ("bot-a.%s" % suffix)).exists())
        self.assertTrue(
            (self.root / "data" / "bot-a" / "queue.jsonl").exists())
        self.assertEqual(self.unit_calls, [("disable", "bot-a")])
        entries = self.audit_entries()
        self.assertEqual(entries[-1]["action"], "bot_delete")


class TestAddChat(AppFixture):
    def setUp(self):
        super().setUp()
        now = time.time()
        self.write_queue("bot-a", [
            _queue_row(1, now - 120, text="tin cũ"),
            _queue_row(2, now - 60, chat_id="chat-mới-abcdef",
                       text="tin từ chat mới", title="Chat Mới"),
        ])

    def test_add_chat_confirm_shows_short_id_only(self):
        session_cookie, csrf = self.login()
        resp = self.post("/bots/bot-a/add-chat", session_cookie, csrf,
                         form={"seq": "2"})
        html = resp.body.decode()
        self.assertEqual(resp.status, 200)
        self.assertIn("Chat Mới", html)
        self.assertIn("chat-mới", html)
        self.assertNotIn("chat-mới-abcdef", html)

    def test_add_chat_execute_adds_full_id_server_side(self):
        session_cookie, csrf = self.login()
        resp = self.post("/bots/bot-a/add-chat", session_cookie, csrf,
                         form={"seq": "2"})
        token = re.search(rb'name="confirm_token" value="([^"]+)"',
                          resp.body).group(1).decode()
        resp = self.post("/bots/bot-a/add-chat/execute", session_cookie,
                         csrf, form={"confirm_token": token})
        self.assertIn("Đã thêm chat", resp.body.decode())
        allowlist = json.loads(
            (self.root / "config" / "bot-a.allowlist.json").read_text())
        self.assertIn("chat-mới-abcdef", allowlist["allowed_chats"])
        entries = self.audit_entries()
        self.assertEqual(entries[-1]["action"], "allowlist_add_chat")
        self.assertNotIn("chat-mới-abcdef", json.dumps(entries))

    def test_add_chat_already_allowed_info_page(self):
        session_cookie, csrf = self.login()
        resp = self.post("/bots/bot-a/add-chat", session_cookie, csrf,
                         form={"seq": "1"})
        self.assertIn("đã được phép từ trước", resp.body.decode())

    def test_add_chat_unknown_seq_404(self):
        session_cookie, csrf = self.login()
        resp = self.post("/bots/bot-a/add-chat", session_cookie, csrf,
                         form={"seq": "99"})
        self.assertEqual(resp.status, 404)

    def test_add_chat_creates_allowlist_file_if_missing(self):
        (self.root / "config" / "bot-a.allowlist.json").unlink()
        session_cookie, csrf = self.login()
        resp = self.post("/bots/bot-a/add-chat", session_cookie, csrf,
                         form={"seq": "2"})
        token = re.search(rb'name="confirm_token" value="([^"]+)"',
                          resp.body).group(1).decode()
        resp = self.post("/bots/bot-a/add-chat/execute", session_cookie,
                         csrf, form={"confirm_token": token})
        self.assertEqual(resp.status, 200)
        allowlist = json.loads(
            (self.root / "config" / "bot-a.allowlist.json").read_text())
        self.assertIn("chat-mới-abcdef", allowlist["allowed_chats"])


class TestVerifyTokenHelper(unittest.TestCase):
    """verify_token.py: chỉ getMe, token qua stdin, không log."""

    def _run_helper(self, platform, base_url, token_bytes):
        import subprocess
        import sys
        repo = Path(__file__).resolve().parents[2]
        helper = repo / "pc" / "ui" / "verify_token.py"
        return subprocess.run(
            [sys.executable, str(helper), "--platform", platform,
             "--base-url", base_url],
            input=token_bytes, capture_output=True, timeout=20)

    def test_verify_zalo_valid_token(self):
        import sys
        repo = Path(__file__).resolve().parents[2]
        sys.path.insert(0, str(repo / "simulators"))
        if not (repo / "simulators" / "fake_zalo_server.py").is_file():
            self.skipTest("thieu simulators/fake_zalo_server.py "
                          "trong cay nay (pham vi PC khong co)")
        from fake_zalo_server import FakeZaloServer
        with FakeZaloServer() as zalo:
            token = zalo.tokens[0]
            proc = self._run_helper("zalo", zalo.base_url,
                                    (token + "\n").encode())
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout.decode("utf-8"))
            self.assertTrue(payload["ok"])
            self.assertTrue(payload["id"])
            self.assertNotIn(token, proc.stdout.decode())
            self.assertNotIn(token, proc.stderr.decode(errors="replace"))

    def test_verify_telegram_valid_token(self):
        import sys
        repo = Path(__file__).resolve().parents[2]
        sys.path.insert(0, str(repo / "simulators"))
        if not (repo / "simulators"
                / "fake_telegram_server.py").is_file():
            self.skipTest("thieu simulators/fake_telegram_server.py "
                          "trong cay nay (pham vi PC khong co)")
        from fake_telegram_server import FakeTelegramServer
        with FakeTelegramServer() as telegram:
            token = telegram.tokens[0]
            proc = self._run_helper("telegram", telegram.base_url,
                                    (token + "\n").encode())
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout.decode("utf-8"))
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["username"], "FakeBot")
            self.assertNotIn(token, proc.stdout.decode())

    def test_verify_bad_token_returns_1_with_error_code(self):
        import sys
        repo = Path(__file__).resolve().parents[2]
        sys.path.insert(0, str(repo / "simulators"))
        if not (repo / "simulators" / "fake_zalo_server.py").is_file():
            self.skipTest("thieu simulators/fake_zalo_server.py "
                          "trong cay nay (pham vi PC khong co)")
        from fake_zalo_server import FakeZaloServer
        with FakeZaloServer() as zalo:
            proc = self._run_helper("zalo", zalo.base_url, b"BADTOKEN\n")
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout.decode("utf-8"))
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["error_code"], 401)
            self.assertNotIn("BADTOKEN", proc.stdout.decode())

    def test_verify_missing_token_returns_2(self):
        import sys
        repo = Path(__file__).resolve().parents[2]
        sys.path.insert(0, str(repo / "simulators"))
        if not (repo / "simulators" / "fake_zalo_server.py").is_file():
            self.skipTest("thieu simulators/fake_zalo_server.py "
                          "trong cay nay (pham vi PC khong co)")
        from fake_zalo_server import FakeZaloServer
        with FakeZaloServer() as zalo:
            proc = self._run_helper("zalo", zalo.base_url, b"\n")
            self.assertEqual(proc.returncode, 2)


if __name__ == "__main__":
    unittest.main()
