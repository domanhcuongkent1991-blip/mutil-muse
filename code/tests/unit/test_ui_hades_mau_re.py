#!/usr/bin/env python3
"""Test đợt mẫu rẻ Hades (PHAN-BIEN-HADES-MAU-RE.md §2 + NS-06):
huy hiệu số lượng, nhãn "cần chủ nhân" + lọc, chip gateway/receiver.

Chạy bằng: python3 -m unittest tests.unit.test_ui_hades_mau_re
Chuẩn: unittest, stdlib-only, không socket, không secret thật.
"""

import json
import re
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import urlencode

from pc.center import center_store
from pc.ui import ui_app, ui_auth, ui_store
from pc.ui.ui_static import APP_CSS

PASSWORD = "mat-khau-dai-123"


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


class HadesFixture(unittest.TestCase):
    """Fixture UI + 2 bot đang bật (bot-a Zalo, bot-b Telegram)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "config").mkdir()
        (self.root / "secrets").mkdir()
        (self.root / "data" / "bot-a").mkdir(parents=True)
        (self.root / "data" / "bot-b").mkdir(parents=True)
        (self.root / "ui-config").mkdir()
        self.now = time.time()
        self.write_registry({
            "bot-a": {"bot_id": "bot-a", "platform": "zalo",
                      "display_name": "Bot A",
                      "enabled": True, "paused": False,
                      "awaiting_muse_sync": False,
                      "token_pending_verification": False},
            "bot-b": {"bot_id": "bot-b", "platform": "telegram",
                      "display_name": "Bot B",
                      "enabled": True, "paused": False,
                      "awaiting_muse_sync": False,
                      "token_pending_verification": False},
        })
        self.write_accounts({
            "muse-chinh": {"display_name": "Muse chính",
                           "center_participating": True},
            "muse-phu": {"display_name": "Muse phụ",
                         "center_participating": True},
            "muse-ngoai": {"display_name": "Muse ngoài",
                           "center_participating": False},
        })
        for account_id in ("muse-chinh", "muse-phu"):
            for kind in ("fetch", "push"):
                path = (self.root / "secrets" /
                        ("center-%s.%s_secret" % (account_id, kind)))
                path.write_text("TEST-FAKE-SECRET-%s\n" % kind,
                                encoding="utf-8")
        self.write_config("bot-a", "zalo", "Bot A")
        self.write_config("bot-b", "telegram", "Bot B")
        self.write_fetch_state({"bot-a": {"served_seq": 2},
                                "bot-b": {"served_seq": 0}})
        self.set_prefs({})
        hashed = ui_auth.hash_password(PASSWORD, n=2 ** 10, r=8, p=1)
        (self.root / "ui-config" / "password.hash").write_text(
            hashed + "\n", encoding="utf-8")
        (self.root / "ui-config" / "platform_endpoints.json").write_text(
            json.dumps({"zalo": "http://127.0.0.1:9",
                        "telegram": "http://127.0.0.1:9"}))
        self.unit_statuses = {"bot-a": "active", "bot-b": "active"}
        self.gateway_status = "active"
        self.receiver_status = "active"
        self.app = ui_app.UiApp(
            self.root,
            unit_runner=lambda a, b: (0, ""),
            unit_status_fn=lambda bot_id: self.unit_statuses.get(
                bot_id, "unknown"),
            tailscale_fn=lambda: {"up": True, "ip": "100.64.0.5"},
            log_fn=lambda bot_id, limit=50: ["log ok"],
            verify_fn=lambda p, u, t: (True, {"id": "1", "name": "Bot"}),
            gateway_status_fn=lambda: self.gateway_status,
            receiver_status_fn=lambda: self.receiver_status)
        self.center = center_store.CenterStore(self.root)

    # -- fixture writers -------------------------------------------------

    def write_registry(self, bots):
        (self.root / "registry.json").write_text(
            json.dumps({"version": 1, "bots": bots}), encoding="utf-8")

    def write_accounts(self, accounts):
        (self.root / "ui-config" / "accounts.json").write_text(
            json.dumps({"version": 1, "accounts": accounts}),
            encoding="utf-8")

    def write_config(self, bot_id, platform, display_name):
        (self.root / "config" / ("%s.json" % bot_id)).write_text(
            json.dumps({"bot_id": bot_id, "platform": platform,
                        "display_name": display_name,
                        "enabled": True, "paused": False}),
            encoding="utf-8")
        (self.root / "config" / ("%s.allowlist.json" % bot_id)).write_text(
            json.dumps({"allowed_chats": ["chat1"],
                        "owner_sender_ids": ["o1"],
                        "default_sender_policy": "deny"}))

    def write_fetch_state(self, payload):
        (self.root / "gateway-fetch-state.json").write_text(
            json.dumps(payload), encoding="utf-8")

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

    def write_alert_events(self, rows):
        (self.root / "ui-config" / "alert_events.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
            encoding="utf-8")

    def prefs_path(self):
        return self.root / "ui-config" / "ui_prefs.json"

    def set_prefs(self, collapsed):
        self.prefs_path().write_text(
            json.dumps({"version": 1, "collapsed": collapsed}),
            encoding="utf-8")

    def create_task(self, assigned_to="muse-phu", due_hours=24,
                    title="Việc thử"):
        """Tạo 1 việc qua store (caller owner), trả task_id."""
        due = time.strftime("%Y-%m-%dT%H:%M:%S+07:00",
                            time.localtime(self.now + due_hours * 3600))
        task, _dup = self.center.create_task(
            "owner", title, "Nội dung việc thử", "nghien-cuu",
            assigned_to, due, "key-%s" % title)
        return task["task_id"]

    def make_dead_and_stale(self):
        """bot-a chết > 15 phút (key dead, cần chủ nhân), bot-b stale
        5-15 phút (key stale, vàng, không cần chủ nhân)."""
        self.write_state("bot-a", self.now - 1000)
        self.write_state("bot-b", self.now - 400)

    # -- request helpers (theo mẫu test_ui_app) --------------------------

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
        csrf_token = re.search(
            rb'name="csrf_token" value="([^"]+)"',
            resp.body).group(1).decode()
        return session_cookie, csrf_token

    def post(self, path, session_cookie, csrf_token, form=None,
             client_ip="127.0.0.1", extra_headers=None):
        payload = dict(form or {})
        payload["csrf_token"] = csrf_token
        headers = {"Cookie": session_cookie}
        headers.update(extra_headers or {})
        return self.app.handle(self.request(
            "POST", path, form=payload, headers=headers,
            client_ip=client_ip))

    def get(self, path, session_cookie, query=None, client_ip="127.0.0.1"):
        return self.app.handle(self.request(
            "GET", path, headers={"Cookie": session_cookie},
            query=query or {}, client_ip=client_ip))

    def fragment(self, session_cookie, query=None):
        """Fragment dashboard (polling 5 giây), trả HTML text."""
        resp = self.get("/fragments/dashboard", session_cookie,
                        query=query or {})
        self.assertEqual(resp.status, 200, resp.body[:200])
        return resp.body.decode()

    def node_section(self, html, key):
        """HTML của 1 node (để kiểm huy hiệu chỉ trong node đó)."""
        match = re.search(
            r'<section class="node" data-node="%s">.*?</section>'
            % re.escape(key), html, re.S)
        self.assertIsNotNone(match, "thiếu node %s" % key)
        return match.group(0)


class TestNodeBadgeCss(HadesFixture):
    """Món 1 — class CSS mới chỉ dùng token Superhuman đã chốt."""

    def test_node_badge_and_chips_classes_exist(self):
        self.assertIn(".node-badge", APP_CSS)
        self.assertIn(".chips", APP_CSS)
        # Huy hiệu tím đã chốt, không dùng cyan của bản xem thử.
        self.assertIn("var(--purple-bg)", APP_CSS)
        # T3k (v0.6.0, phong cách C — frag-04 §4.1): cyan #38bdf8 nay
        # là nút chính/link ở theme tối, nên chỉ kiểm riêng rule
        # .node-badge vẫn dùng token secondary (tím), không dùng cyan.
        badge = re.search(r"\.node-badge \{[^}]*\}", APP_CSS, re.S)
        self.assertIsNotNone(badge)
        self.assertIn("var(--secondary-bg)", badge.group(0))
        self.assertIn("var(--secondary-text)", badge.group(0))
        self.assertNotIn("#38bdf8", badge.group(0))


class TestNodeBadgeDashboard(HadesFixture):
    """Món 1 — huy hiệu từng node trên tab chính/nền tảng."""

    def test_bot_node_badge_counts_all_bots(self):
        session_cookie, _ = self.login()
        html = self.fragment(session_cookie, {})
        self.assertRegex(html, r">Bot<span class=\"node-badge\">2</span>"
                               r"</h2>")

    def test_platform_bot_node_badge_counts_platform_only(self):
        session_cookie, _ = self.login()
        html = self.fragment(session_cookie, {"tab": ["zalo"]})
        self.assertRegex(html, r">Bot Zalo<span class=\"node-badge\">1"
                               r"</span></h2>")
        html = self.fragment(session_cookie, {"tab": ["telegram"]})
        self.assertRegex(html, r">Bot Telegram<span class=\"node-badge\">1"
                               r"</span></h2>")

    def test_bot_badge_hidden_when_no_bots(self):
        self.write_registry({})
        session_cookie, _ = self.login()
        html = self.fragment(session_cookie, {})
        self.assertNotIn('<span class="node-badge">', html)

    def test_activity_badge_when_open(self):
        self.write_queue("bot-a", [
            _queue_row(1, self.now - 120),
            _queue_row(2, self.now - 60)])
        session_cookie, _ = self.login()
        html = self.fragment(session_cookie, {})
        self.assertRegex(
            html, r">Hoạt động mới nhất<span class=\"node-badge\">2"
                  r"</span></h2>")

    def test_activity_badge_none_when_closed(self):
        self.write_queue("bot-a", [
            _queue_row(1, self.now - 120),
            _queue_row(2, self.now - 60)])
        self.set_prefs({"activity": True})
        session_cookie, _ = self.login()
        html = self.fragment(session_cookie, {})
        section = self.node_section(html, "activity")
        self.assertNotIn("node-badge", section)

    def test_no_live_badge_on_stats_strip(self):
        session_cookie, _ = self.login()
        html = self.fragment(session_cookie, {})
        self.assertNotIn("LIVE", html)
        section = self.node_section(html, "five-stats")
        self.assertNotIn("node-badge", section)


class TestNodeBadgeAlerts(HadesFixture):
    """Món 1 — huy hiệu node cảnh báo + lịch sử sự kiện."""

    def test_open_alerts_badge_counts_filtered(self):
        self.write_state("bot-a", self.now - 1000)
        session_cookie, _ = self.login()
        html = self.fragment(session_cookie, {"tab": ["alerts"]})
        self.assertRegex(
            html, r">Cảnh báo đang mở<span class=\"node-badge\">1"
                  r"</span></h2>")

    def test_event_history_badge_when_open(self):
        self.write_alert_events([
            {"ts": self.now - 60, "kind": "raised", "bot_id": "bot-a",
             "key": "dead", "text": "Chết", "level": "red"},
            {"ts": self.now - 120, "kind": "acked", "bot_id": "bot-b",
             "key": "stale", "text": "Cũ", "level": "yellow"},
        ])
        session_cookie, _ = self.login()
        html = self.fragment(session_cookie,
                             {"tab": ["alerts"], "view": ["history"]})
        self.assertRegex(
            html, r">Lịch sử sự kiện 30 ngày<span class=\"node-badge\">2"
                  r"</span></h2>")

    def test_event_history_badge_none_when_closed(self):
        self.write_alert_events([
            {"ts": self.now - 60, "kind": "raised", "bot_id": "bot-a",
             "key": "dead", "text": "Chết", "level": "red"},
        ])
        self.set_prefs({"event-history-30d": True})
        session_cookie, _ = self.login()
        html = self.fragment(session_cookie,
                             {"tab": ["alerts"], "view": ["history"]})
        section = self.node_section(html, "event-history-30d")
        self.assertNotIn("node-badge", section)


class TestNodeBadgeCenter(HadesFixture):
    """Món 1 — huy hiệu 2 tiêu đề mục tab Trung tâm."""

    def test_center_titles_badges(self):
        self.create_task(title="Việc 1")
        self.create_task(title="Việc 2")
        session_cookie, _ = self.login()
        html = self.fragment(session_cookie, {"tab": ["center"]})
        self.assertRegex(html, r"<h2>Việc<span class=\"node-badge\">2"
                               r"</span></h2>")
        self.assertRegex(html, r"<h2>Tài khoản<span class=\"node-badge\">3"
                               r"</span></h2>")

    def test_center_badges_hidden_when_empty(self):
        session_cookie, _ = self.login()
        html = self.fragment(session_cookie, {"tab": ["center"]})
        # 0 việc -> ẩn; 3 tài khoản mẫu vẫn hiện.
        self.assertNotIn("<h2>Việc<span", html)
        self.assertRegex(html, r"<h2>Tài khoản<span class=\"node-badge\">3"
                               r"</span></h2>")


class TestNeedsOwnerLabel(HadesFixture):
    """Món 2 — ánh xạ nhãn theo key, không theo level."""

    def test_mapping_keys(self):
        self.assertEqual(ui_store.NEEDS_OWNER_KEYS,
                         ("token", "dead", "unit", "dual-fetch"))
        self.assertTrue(ui_store.alert_needs_owner({"key": "token"}))
        self.assertTrue(ui_store.alert_needs_owner({"key": "dead"}))
        self.assertTrue(ui_store.alert_needs_owner({"key": "unit"}))
        self.assertTrue(ui_store.alert_needs_owner({"key": "dual-fetch"}))
        self.assertFalse(ui_store.alert_needs_owner({"key": "stale"}))
        self.assertFalse(ui_store.alert_needs_owner({"key": "rate"}))
        self.assertFalse(ui_store.alert_needs_owner({"key": "backlog"}))
        self.assertFalse(ui_store.alert_needs_owner({}))
        self.assertFalse(ui_store.alert_needs_owner(None))

    def test_owner_chip_only_on_open_view(self):
        self.make_dead_and_stale()
        session_cookie, _ = self.login()
        html = self.fragment(session_cookie, {"tab": ["alerts"]})
        # 2 cảnh báo đang mở (dead đỏ + stale vàng) nhưng chỉ 1 chip.
        self.assertEqual(html.count("CẦN CHỦ NHÂN"), 1)
        self.assertIn("Bot không lấy được tin hơn 15 phút", html)
        self.assertIn("Chưa lấy được tin mới hơn 5 phút", html)

    def test_owner_chip_absent_in_history_view(self):
        self.make_dead_and_stale()
        session_cookie, _ = self.login()
        html = self.fragment(session_cookie,
                             {"tab": ["alerts"], "view": ["history"]})
        self.assertNotIn("CẦN CHỦ NHÂN", html)
        self.assertNotIn("Chỉ cảnh báo cần chủ nhân", html)

    def test_filter_need_owner_shows_only_owner(self):
        self.make_dead_and_stale()
        session_cookie, _ = self.login()
        html = self.fragment(session_cookie,
                             {"tab": ["alerts"], "need_owner": ["1"]})
        self.assertIn("Bot không lấy được tin hơn 15 phút", html)
        self.assertNotIn("Chưa lấy được tin mới hơn 5 phút", html)
        # Checkbox đã tick + hiện số đếm (NS-02).
        self.assertIn('name="need_owner" value="1" checked', html)
        self.assertIn("Chỉ cảnh báo cần chủ nhân (1)", html)

    def test_filter_empty_text_when_no_match(self):
        # Chỉ có cảnh báo stale (không cần chủ nhân) + lọc bật.
        self.write_state("bot-b", self.now - 400)
        session_cookie, _ = self.login()
        html = self.fragment(session_cookie,
                             {"tab": ["alerts"], "need_owner": ["1"]})
        self.assertIn("Không có cảnh báo nào cần chủ nhân đang mở.", html)
        section = self.node_section(html, "open-alerts")
        self.assertNotIn("node-badge", section)

    def test_view_link_drops_need_owner_for_history(self):
        # NS-01: link sang lịch sử không mang need_owner.
        self.make_dead_and_stale()
        session_cookie, _ = self.login()
        html = self.fragment(session_cookie,
                             {"tab": ["alerts"], "need_owner": ["1"]})
        open_link = re.search(
            r'href="/\?tab=alerts&amp;view=open[^"]*"', html)
        self.assertIsNotNone(open_link)
        self.assertIn("need_owner=1", open_link.group(0))
        history_link = re.search(
            r'href="/\?tab=alerts&amp;view=history[^"]*"', html)
        self.assertIsNotNone(history_link)
        self.assertNotIn("need_owner", history_link.group(0))


class TestNeedOwnerRoundTrip(HadesFixture):
    """Món 2 — need_owner đi đủ 5 điểm nối dây."""

    def test_params_validates_need_owner(self):
        req = self.request("GET", "/fragments/dashboard", query={
            "tab": ["alerts"], "need_owner": ["1"]})
        params = ui_app.UiApp._dashboard_params(req)
        self.assertEqual(params["need_owner"], "1")
        req = self.request("GET", "/fragments/dashboard", query={
            "tab": ["alerts"], "need_owner": ["x"]})
        params = ui_app.UiApp._dashboard_params(req)
        self.assertEqual(params["need_owner"], "")

    def test_query_keeps_need_owner_only_on_alerts_tab(self):
        base = {"tab": "alerts", "dir": "all", "view": "open",
                "platform": "", "bot": "", "account": "", "q": "",
                "status": "", "kind": "", "overdue": "",
                "need_owner": "1"}
        frag = ui_app.UiApp._dashboard_query(base)
        self.assertEqual(frag.get("need_owner"), "1")
        frag = ui_app.UiApp._dashboard_query(dict(base, tab="all"))
        self.assertNotIn("need_owner", frag)

    def test_ack_keeps_need_owner(self):
        self.write_state("bot-a", self.now - 1000)
        session_cookie, csrf = self.login()
        resp = self.post("/alerts/ack", session_cookie, csrf, {
            "bot_id": "bot-a", "key": "dead", "view": "open",
            "bot": "", "platform": "", "need_owner": "1"})
        self.assertEqual(resp.status, 302, resp.body[:200])
        location = resp.headers["Location"]
        self.assertIn("need_owner=1", location)
        self.assertIn("tab=alerts", location)


class TestStatusChips(HadesFixture):
    """Món 3 — chip gateway/receiver: đủ 2 chip, 3 trạng thái."""

    def test_chips_three_states(self):
        cases = [
            (("active", "inactive"),
             ('<span class="chip green">Gateway: đang chạy</span>',
              '<span class="chip red">Receiver: đang tắt</span>')),
            (("inactive", "unknown"),
             ('<span class="chip red">Gateway: đang tắt</span>',
              '<span class="chip gray">Receiver: không rõ</span>')),
            (("unknown", "active"),
             ('<span class="chip gray">Gateway: không rõ</span>',
              '<span class="chip green">Receiver: đang chạy</span>')),
        ]
        session_cookie, _ = self.login()
        for (gw, rc), (gw_chip, rc_chip) in cases:
            with self.subTest(gateway=gw, receiver=rc):
                self.gateway_status = gw
                self.receiver_status = rc
                html = self.fragment(session_cookie, {})
                self.assertIn(gw_chip, html)
                self.assertIn(rc_chip, html)

    def test_chips_before_nav_on_all_tabs(self):
        session_cookie, _ = self.login()
        for query in ({}, {"tab": ["center"]}, {"tab": ["alerts"]}):
            with self.subTest(query=query):
                html = self.fragment(session_cookie, query)
                self.assertIn('<div class="chips">', html)
                self.assertLess(html.index('<div class="chips">'),
                                html.index('data-tab="all"'))
                self.assertIn("Gateway:", html)
                self.assertIn("Receiver:", html)

    def test_chips_not_on_login_page(self):
        resp = self.app.handle(self.request("GET", "/login"))
        self.assertEqual(resp.status, 200)
        self.assertNotIn("Gateway:", resp.body.decode())


if __name__ == "__main__":
    unittest.main()
