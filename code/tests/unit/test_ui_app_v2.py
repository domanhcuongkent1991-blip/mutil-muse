#!/usr/bin/env python3
"""Test V2 cho ứng dụng Web UI qua UiApp.handle: tab, lọc hoạt động,
xác nhận cảnh báo, lọc trang chi tiết, mẫu lần lấy tin, sự kiện cảnh
báo. Không cần socket. unittest, stdlib-only."""

import json
import re
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import urlencode

from pc.ui import ui_app, ui_auth, ui_store

PASSWORD = "mat-khau-dung-123"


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


class AppFixtureV2(unittest.TestCase):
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
        self.now = now
        self.write_registry({
            "bot-a": {"bot_id": "bot-a", "platform": "zalo",
                      "display_name": "Bot A",
                      "enabled": True, "paused": False,
                      "awaiting_muse_sync": False,
                      "token_pending_verification": False},
            "bot-b": {"bot_id": "bot-b", "platform": "telegram",
                      "display_name": "Bot B",
                      "enabled": False, "paused": False,
                      "awaiting_muse_sync": True,
                      "token_pending_verification": False},
        })
        self.write_config("bot-a", "zalo", "Bot A")
        self.write_config("bot-b", "telegram", "Bot B")
        self.write_allowlist("bot-a", ["chat1"])
        self.write_state("bot-a", now)
        self.write_state("bot-b", now)
        self.write_queue("bot-a", [
            _queue_row(1, now - 120, text="TIN-DEN-1"),
            _queue_row(2, now - 60, text="TIN-DEN-2"),
        ])
        self.write_replies("bot-a", [_reply_row("d1", now - 30,
                                                text="TRA-LOI-1")])
        self.write_fetch_state({"bot-a": {"served_seq": 2},
                                "bot-b": {"served_seq": 0}})
        hashed = ui_auth.hash_password(PASSWORD, n=2 ** 10, r=8, p=1)
        (self.root / "ui-config" / "password.hash").write_text(hashed + "\n")
        (self.root / "ui-config" / "platform_endpoints.json").write_text(
            json.dumps({"zalo": "http://127.0.0.1:9",
                        "telegram": "http://127.0.0.1:9"}))
        self.unit_statuses = {"bot-a": "active", "bot-b": "inactive"}
        self.app = ui_app.UiApp(
            self.root,
            unit_runner=lambda a, b: (0, "ok"),
            unit_status_fn=lambda bot_id: self.unit_statuses.get(
                bot_id, "unknown"),
            tailscale_fn=lambda: {"up": True, "ip": "100.64.0.5"},
            log_fn=lambda bot_id, limit=50: ["poll ok"],
            verify_fn=lambda p, u, t: (True, {"id": "999", "name": "Bot",
                                              "username": None}))

    # -- fixture writers -------------------------------------------------
    def write_registry(self, bots):
        (self.root / "registry.json").write_text(
            json.dumps({"version": 1, "bots": bots}), encoding="utf-8")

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

    def login(self, password=PASSWORD):
        resp = self.app.handle(self.request("GET", "/login"))
        csrf = re.search(rb'name="login_csrf" value="([^"]+)"',
                         resp.body).group(1).decode()
        cookie = resp.headers["Set-Cookie"].split(";")[0]
        resp = self.app.handle(self.request(
            "POST", "/login",
            form={"password": password, "login_csrf": csrf},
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

    def post(self, path, session_cookie, csrf_token, form=None):
        payload = dict(form or {})
        payload["csrf_token"] = csrf_token
        return self.app.handle(self.request(
            "POST", path, form=payload,
            headers={"Cookie": session_cookie}))


class TestTabs(AppFixtureV2):
    def test_default_tab_all_shows_both_bots_and_stats(self):
        session_cookie, _ = self.login()
        html = self.get("/", session_cookie).body.decode()
        self.assertIn('class="tab active" data-tab="all"', html)
        self.assertIn("Bot A", html)
        self.assertIn("Bot B", html)
        self.assertIn("Tin đến hôm nay", html)
        self.assertIn("100.64.0.5", html)

    def test_problem_bot_card_comes_first(self):
        # Bot B có cảnh báo chờ đồng bộ; Bot A khỏe -> B lên đầu.
        session_cookie, _ = self.login()
        html = self.get("/", session_cookie).body.decode()
        self.assertLess(html.index("Bot B"), html.index("Bot A"))

    def test_zalo_tab_only_zalo_bots_full_cards(self):
        session_cookie, _ = self.login()
        html = self.get("/", session_cookie,
                        query={"tab": ["zalo"]}).body.decode()
        self.assertIn('class="tab active" data-tab="zalo"', html)
        self.assertIn("Bot A", html)
        self.assertNotIn("Bot B", html)
        self.assertIn("Quota ước tính", html)
        self.assertIn("Xem thêm", html)

    def test_telegram_tab_only_telegram_bots(self):
        session_cookie, _ = self.login()
        html = self.get("/", session_cookie,
                        query={"tab": ["telegram"]}).body.decode()
        self.assertIn("Bot B", html)
        self.assertNotIn("Bot A", html)

    def test_invalid_tab_defaults_to_all(self):
        # (L6, 21/11 — hanh vi doi theo quyet chu nhan, khong phai
        # lam yeu test) Tab sai ten khong con fallback lang le ve
        # tab all nua: luot tai trang day du redirect 302 ve
        # ?tab=all&notice=tab-khong-hop-le; mo URL dich thi thay
        # noi dung tab all + banner bao loi.
        session_cookie, _ = self.login()
        resp = self.get("/", session_cookie,
                        query={"tab": ["bogus"]})
        self.assertEqual(resp.status, 302)
        self.assertEqual(resp.headers["Location"],
                         "/?tab=all&notice=tab-khong-hop-le")
        html = self.get("/", session_cookie, query={
            "tab": ["all"],
            "notice": ["tab-khong-hop-le"]}).body.decode()
        self.assertIn("Bot A", html)
        self.assertIn("Bot B", html)
        self.assertIn("Tab không tồn tại — đã chuyển về tab Tất cả.",
                      html)

    def test_fragment_preserves_tab_and_has_no_html_shell(self):
        session_cookie, _ = self.login()
        resp = self.get("/fragments/dashboard", session_cookie,
                        query={"tab": ["zalo"]})
        html = resp.body.decode()
        self.assertEqual(resp.status, 200)
        self.assertNotIn("<html", html)
        self.assertIn("Bot A", html)
        self.assertNotIn("Bot B", html)

    def test_dashboard_page_fragment_url_keeps_tab(self):
        session_cookie, _ = self.login()
        html = self.get("/", session_cookie,
                        query={"tab": ["telegram"]}).body.decode()
        self.assertIn("tab=telegram", html)


class TestActivityFilters(AppFixtureV2):
    def test_direction_out_hides_incoming(self):
        session_cookie, _ = self.login()
        html = self.get("/", session_cookie,
                        query={"dir": ["out"]}).body.decode()
        self.assertIn("TRA-LOI-1", html)
        # TIN-DEN-1 không phải tin gần nhất nên chỉ có thể hiện ở feed.
        self.assertNotIn("TIN-DEN-1", html)

    def test_bot_filter(self):
        session_cookie, _ = self.login()
        self.write_queue("bot-b", [_queue_row(1, self.now - 10,
                                              text="TIN-TELEGRAM")])
        html = self.get("/", session_cookie,
                        query={"bot": ["bot-b"]}).body.decode()
        self.assertIn("TIN-TELEGRAM", html)
        self.assertNotIn("TIN-DEN-1", html)

    def test_attention_filter(self):
        session_cookie, _ = self.login()
        self.write_fetch_state({"bot-a": {"served_seq": 1},
                                "bot-b": {"served_seq": 0}})
        self.write_queue("bot-a", [
            _queue_row(1, self.now - 120, text="TIN-DEN-1"),
            _queue_row(2, self.now - 600, text="TIN-TON-LAU"),
        ])
        html = self.get("/", session_cookie,
                        query={"dir": ["attention"]}).body.decode()
        self.assertIn("TIN-TON-LAU", html)
        self.assertIn("Cần chú ý", html)
        self.assertNotIn("TIN-DEN-1", html)

    def test_search_only_within_displayed_window(self):
        session_cookie, _ = self.login()
        rows = [_queue_row(seq, self.now - (40 - seq) * 60,
                           text="TIN-%02d" % seq)
                for seq in range(1, 36)]
        rows[0]["record"]["text"] = "ZEBRA-CU"
        rows[0]["record"]["event_id"] = "ev1"
        rows[0]["event_id"] = "ev1"
        self.write_queue("bot-a", rows)
        self.write_fetch_state({"bot-a": {"served_seq": 35},
                                "bot-b": {"served_seq": 0}})
        html = self.get("/", session_cookie,
                        query={"q": ["ZEBRA-CU"]}).body.decode()
        # Tin cũ nằm ngoài cửa sổ 30 dòng: tìm không thấy -> không có
        # dòng tin nào, chỉ còn dòng ghi chú trống (chuỗi truy vấn vẫn
        # hiện trong ô tìm kiếm và link giữ bộ lọc — đó không phải kết
        # quả tìm kiếm).
        self.assertIn("Chưa có hoạt động nào", html)
        self.assertNotIn('<div class="msg', html)
        html = self.get("/", session_cookie,
                        query={"q": ["TIN-35"]}).body.decode()
        self.assertIn("TIN-35", html)
        self.assertNotIn("Chưa có hoạt động nào", html)


class TestAlertAck(AppFixtureV2):
    def _make_stale(self):
        self.write_state("bot-a", self.now,
                         last_poll_at=_iso(self.now - 400),
                         updated_at=_iso(self.now - 400))

    def test_alerts_tab_lists_open_alert_with_ack_button(self):
        self._make_stale()
        session_cookie, _ = self.login()
        html = self.get("/", session_cookie,
                        query={"tab": ["alerts"]}).body.decode()
        self.assertIn("Cảnh báo", html)
        self.assertIn("/alerts/ack", html)
        self.assertIn("Đã xem / Xác nhận", html)
        self.assertIn('<span class="badge">', html)

    def test_ack_flow_hides_alert_and_logs_history(self):
        self._make_stale()
        session_cookie, csrf = self.login()
        # Mở tab cảnh báo để trạng thái được ghi.
        self.get("/", session_cookie, query={"tab": ["alerts"]})
        resp = self.post("/alerts/ack", session_cookie, csrf, form={
            "bot_id": "bot-a", "key": "stale", "view": "open"})
        self.assertEqual(resp.status, 302)
        self.assertIn("tab=alerts", resp.headers["Location"])
        # Lọc riêng bot-a: cảnh báo đã xác nhận thì ẩn khỏi xem mặc định
        # (bot-b vẫn còn cảnh báo chờ đồng bộ nên không lọc chung).
        html = self.get("/", session_cookie,
                        query={"tab": ["alerts"],
                               "bot": ["bot-a"]}).body.decode()
        self.assertIn("Không có cảnh báo nào đang mở", html)
        html = self.get("/", session_cookie,
                        query={"tab": ["alerts"],
                               "view": ["history"],
                               "bot": ["bot-a"]}).body.decode()
        self.assertIn("Đã xác nhận", html)

    def test_ack_requires_post(self):
        session_cookie, _ = self.login()
        resp = self.get("/alerts/ack", session_cookie)
        self.assertEqual(resp.status, 405)

    def test_ack_requires_csrf(self):
        session_cookie, _ = self.login()
        resp = self.app.handle(self.request(
            "POST", "/alerts/ack",
            form={"bot_id": "bot-a", "key": "stale"},
            headers={"Cookie": session_cookie}))
        self.assertEqual(resp.status, 403)

    def test_ack_unknown_bot_or_key_is_404(self):
        session_cookie, csrf = self.login()
        resp = self.post("/alerts/ack", session_cookie, csrf, form={
            "bot_id": "bot-khong-co", "key": "stale"})
        self.assertEqual(resp.status, 404)
        resp = self.post("/alerts/ack", session_cookie, csrf, form={
            "bot_id": "bot-a", "key": "bogus"})
        self.assertEqual(resp.status, 404)

    def test_alerts_tab_filters_by_bot_and_platform(self):
        self._make_stale()
        session_cookie, _ = self.login()
        # bot-a là Zalo: lọc bot-a + nền tảng Telegram -> trống.
        html = self.get("/", session_cookie,
                        query={"tab": ["alerts"], "bot": ["bot-a"],
                               "platform": ["telegram"]}).body.decode()
        self.assertIn("Không có cảnh báo nào đang mở", html)
        # Lọc bot-b (Telegram): chỉ còn cảnh báo chờ đồng bộ của bot-b.
        html = self.get("/", session_cookie,
                        query={"tab": ["alerts"],
                               "bot": ["bot-b"]}).body.decode()
        self.assertIn("Chờ đồng bộ", html)
        self.assertNotIn("Chưa lấy được tin mới", html)


class TestDetailV2(AppFixtureV2):
    def test_detail_shows_daily_stats_health_and_alert_history(self):
        session_cookie, _ = self.login()
        html = self.get("/bots/bot-a", session_cookie).body.decode()
        self.assertIn("Thống kê theo ngày", html)
        self.assertIn("Lịch sử cảnh báo", html)
        self.assertIn('class="dot', html)
        self.assertIn("Đồng bộ trả lời", html)

    def test_detail_chat_filter(self):
        session_cookie, _ = self.login()
        self.write_queue("bot-a", [
            _queue_row(1, self.now - 120, chat_id="chat-1",
                       text="TIN-CHAT-1", title="Chat Một"),
            _queue_row(2, self.now - 60, chat_id="chat-2",
                       text="TIN-CHAT-2", title="Chat Hai"),
        ])
        key = ui_store.chat_filter_key("chat-2")
        html = self.get("/bots/bot-a", session_cookie,
                        query={"chat": [key]}).body.decode()
        self.assertIn("TIN-CHAT-2", html)
        self.assertNotIn("TIN-CHAT-1", html)
        self.assertNotIn("chat-2", html)

    def test_detail_status_filter(self):
        session_cookie, _ = self.login()
        html = self.get("/bots/bot-a", session_cookie,
                        query={"status": ["sent"]}).body.decode()
        self.assertIn("TRA-LOI-1", html)
        self.assertNotIn("TIN-DEN-1", html)

    def test_detail_invalid_status_ignored(self):
        session_cookie, _ = self.login()
        html = self.get("/bots/bot-a", session_cookie,
                        query={"status": ["bogus"]}).body.decode()
        self.assertIn("TIN-DEN-1", html)
        self.assertIn("TRA-LOI-1", html)


class TestRecording(AppFixtureV2):
    def test_dashboard_hit_records_poll_sample_for_enabled_bot(self):
        session_cookie, _ = self.login()
        self.get("/", session_cookie)
        samples_a = self.root / "ui-config" / "poll_history" / "bot-a.jsonl"
        self.assertTrue(samples_a.exists())
        self.assertEqual(len(samples_a.read_text().splitlines()), 1)
        samples_b = self.root / "ui-config" / "poll_history" / "bot-b.jsonl"
        self.assertFalse(samples_b.exists())

    def test_dashboard_hit_records_alert_event(self):
        self.write_state("bot-a", self.now,
                         last_poll_at=_iso(self.now - 400),
                         updated_at=_iso(self.now - 400))
        session_cookie, _ = self.login()
        self.get("/", session_cookie)
        events = ui_store.read_alert_events(self.root, time.time())
        self.assertTrue(any(e["kind"] == "raised" and
                            e["bot_id"] == "bot-a" for e in events))


if __name__ == "__main__":
    unittest.main()
