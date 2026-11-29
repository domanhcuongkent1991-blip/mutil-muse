#!/usr/bin/env python3
"""Test cảnh báo trùng lấy (doc 09 §5, F27, UC-44) — MỤC B.

Fetch-state được ghi trực tiếp theo đúng schema gateway (§3.3) để mô
phỏng 2 fetcher cùng secret khác nhãn; gateway thật thuộc đội 2, test
tích hợp gateway+UI (#5 đầy đủ) cần code gateway xong mới chạy được
(xem báo cáo). Không secret thật.
"""

from __future__ import annotations

import json
import re
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

from pc.ui import ui_app, ui_auth, ui_store

PASSWORD = "mat-khau-gia-123"


def _iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def _label_entry(now, offsets, count=30):
    """Mục fetch_labels: recent_seen_at từ các offset giây trước now."""
    stamps = [_iso(now - off) for off in offsets]
    return {"first_seen_at": stamps[-1] if stamps else _iso(now),
            "last_seen_at": stamps[0] if stamps else _iso(now),
            "fetch_count": count, "recent_seen_at": stamps}


def _fetch_state(now, labels, unlabelled=None, fetch_count=50):
    entry = {"fetch_count": fetch_count, "last_fetch_at": _iso(now),
             "served_seq": 0, "fetch_labels": labels}
    if unlabelled is not None:
        entry["unlabelled"] = unlabelled
    return {"version": 1, "bots": {"bot-a": entry}}


def _transfer_record(now, current_step=4, step8_done=False,
                     from_id="muse-chinh", to_id="muse-phu",
                     from_label="muse-chinh"):
    steps = {}
    for step_no in range(10):
        if step_no < current_step:
            status = "done"
        elif step_no == current_step:
            status = "current"
        else:
            status = "locked"
        steps[str(step_no)] = {"status": status,
                               "at": _iso(now - 60) if status == "done"
                               else None}
    if step8_done:
        steps["8"] = {"status": "done", "at": _iso(now - 30)}
    return {
        "transfer_id": "tr-bot-a-%d-x7k2" % int(now),
        "bot_id": "bot-a", "from_account_id": from_id,
        "from_label_at_start": from_label, "to_account_id": to_id,
        "status": "active", "revision": 3, "current_step": current_step,
        "created_at": _iso(now - 3600), "last_progress_at": _iso(now - 60),
        "expires_at": _iso(now + 3600),
        "history_choice": None, "cursor_step2": None, "cursor_step5": None,
        "cursor_start_choice": None, "pending_reply_choice": None,
        "pending_count": None, "history_keep_decision": None,
        "step7_started_at": None, "step7_fetch_count_at_start": None,
        "step7_marker": None, "step7_attempt": 1,
        "step7_marker_found_at": None, "steps": steps,
        "rollback_reason": None, "cancel_reason": None,
    }


class DualFetchFixture(unittest.TestCase):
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
        self.now = time.time()
        self.write_registry({
            "bot-a": {"bot_id": "bot-a", "platform": "zalo",
                      "display_name": "Bot A", "enabled": True,
                      "paused": False, "awaiting_muse_sync": False,
                      "token_pending_verification": False,
                      "owner_account": "muse-chinh"},
        })
        self.write_config("bot-a", "zalo", "Bot A")
        self.write_allowlist("bot-a", ["chat1"])
        self.write_state("bot-a", self.now)
        self.write_queue("bot-a", [])
        self.write_accounts({
            "muse-chinh": {"display_name": "Muse chính", "notes": "",
                           "created_at": ""},
            "muse-phu": {"display_name": "Muse phụ", "notes": "",
                         "created_at": ""},
        })
        hashed = ui_auth.hash_password(PASSWORD, n=2 ** 10, r=8, p=1)
        (self.root / "ui-config" / "password.hash").write_text(hashed + "\n")
        self.app = ui_app.UiApp(
            self.root,
            unit_runner=lambda a, b: (0, "ok"),
            unit_status_fn=lambda bot_id: "active",
            tailscale_fn=lambda: {"up": True, "ip": "100.64.0.5"},
            log_fn=lambda bot_id, limit=50: [],
            verify_fn=lambda p, u, t: (True, {"id": "999"}))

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

    def write_transfers(self, transfers):
        (self.root / "ui-config" / "transfers.json").write_text(
            json.dumps({"version": 1, "transfers": transfers},
                       ensure_ascii=False), encoding="utf-8")

    def summary(self, now=None):
        now = self.now if now is None else now
        entry = self.read_registry()["bots"]["bot-a"]
        return ui_store.bot_summary(self.root, "bot-a", entry, now=now,
                                    unit_state="active")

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
        resp = self.app.handle(self.request(
            "GET", "/", headers={"Cookie": session_cookie}))
        csrf_token = re.search(
            rb'name="csrf_token" value="([^"]+)"', resp.body).group(1).decode()
        return session_cookie, csrf_token

    def get(self, path, session_cookie, query=None):
        return self.app.handle(self.request(
            "GET", path, headers={"Cookie": session_cookie},
            query=query or {}))

    def alert_events(self):
        path = self.root / "ui-config" / "alert_events.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in
                path.read_text(encoding="utf-8").splitlines() if line.strip()]


class TestActiveLabels(unittest.TestCase):
    def test_two_recent_each_counts(self):
        now = time.time()
        labels = {"a": _label_entry(now, [10, 20]),
                  "b": _label_entry(now, [15, 25])}
        self.assertEqual(ui_store.active_fetch_labels(labels, now),
                         {"a", "b"})

    def test_single_recent_does_not_count(self):
        now = time.time()
        labels = {"a": _label_entry(now, [10]),
                  "b": _label_entry(now, [15, 25])}
        self.assertEqual(ui_store.active_fetch_labels(labels, now), {"b"})

    def test_old_marks_outside_window(self):
        now = time.time()
        labels = {"a": _label_entry(now, [400, 500])}
        self.assertEqual(ui_store.active_fetch_labels(labels, now), set())

    def test_malformed_data_safe(self):
        now = time.time()
        self.assertEqual(ui_store.active_fetch_labels(None, now), set())
        self.assertEqual(ui_store.active_fetch_labels({"a": "x"}, now),
                         set())
        self.assertEqual(
            ui_store.active_fetch_labels(
                {"a": {"recent_seen_at": ["không phải iso", 123]}}, now),
            set())


class TestDualFetchAlert(DualFetchFixture):
    def _two_labels(self):
        self.write_fetch_state(_fetch_state(self.now, {
            "muse-chinh": _label_entry(self.now, [10, 20]),
            "muse-phu": _label_entry(self.now, [15, 25]),
        }))

    def test_two_active_labels_raise_red_alert(self):
        # Checklist §13 #5 (nửa UI: fetch-state mô phỏng gateway).
        self._two_labels()
        summary = self.summary()
        alerts = [a for a in summary["alerts"] if a["key"] == "dual-fetch"]
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["level"], "red")
        self.assertIn("Có thể 2 tài khoản đang cùng lấy tin", alerts[0]["text"])
        self.assertIn("nhãn tự khai gần đây", alerts[0]["text"])
        self.assertIn("muse-chinh", alerts[0]["text"])
        self.assertIn("muse-phu", alerts[0]["text"])

    def test_alert_text_never_overclaims(self):
        # Checklist §13 #10 (mức câu chữ, kiểm tra thêm ở HTML bên dưới).
        self._two_labels()
        text = [a for a in self.summary()["alerts"]
                if a["key"] == "dual-fetch"][0]["text"]
        for banned in ("Đã phát hiện 2 tài khoản", "đang lấy trộm",
                       "Chắc chắn trùng lấy"):
            self.assertNotIn(banned, text)

    def test_one_label_no_alert(self):
        # Checklist §13 #6: 2 fetcher cùng nhãn -> không báo.
        self.write_fetch_state(_fetch_state(self.now, {
            "muse-chinh": _label_entry(self.now, [10, 20, 30, 40]),
        }))
        keys = [a["key"] for a in self.summary()["alerts"]]
        self.assertNotIn("dual-fetch", keys)

    def test_label_plus_unlabelled_no_alert(self):
        # Checklist §13 #7 (phần điều kiện nổ).
        self.write_fetch_state(_fetch_state(
            self.now, {"muse-chinh": _label_entry(self.now, [10, 20])},
            unlabelled=_label_entry(self.now, [12, 22], count=5)))
        keys = [a["key"] for a in self.summary()["alerts"]]
        self.assertNotIn("dual-fetch", keys)

    def test_disabled_bot_still_alerts(self):
        # Checklist §13 #11: nhánh ngoài khối enabled.
        self._two_labels()
        bots = self.read_registry()["bots"]
        bots["bot-a"]["enabled"] = False
        self.write_registry(bots)
        keys = [a["key"] for a in self.summary()["alerts"]]
        self.assertIn("dual-fetch", keys)

    def test_missing_label_fields_safe_no_crash(self):
        # Checklist §13 #13: gateway cũ -> không báo, không crash.
        self.write_fetch_state({"bot-a": {"served_seq": 0, "fetch_count": 3}})
        summary = self.summary()
        keys = [a["key"] for a in summary["alerts"]]
        self.assertNotIn("dual-fetch", keys)
        self.assertEqual(summary["fetch_labels"], {})

    def test_alert_clears_when_one_side_stops(self):
        # Checklist §13 #5 (phần tự hết trong cửa sổ 5 phút).
        self._two_labels()
        summary = self.summary()
        ui_store.update_alert_state(self.root, [summary], self.now)
        raised = [e for e in self.alert_events()
                  if e["kind"] == "raised" and e["key"] == "dual-fetch"]
        self.assertEqual(len(raised), 1)
        # 1 bên dừng: mốc của nó trượt khỏi cửa sổ 5 phút.
        later = self.now + 400
        self.write_fetch_state(_fetch_state(later, {
            "muse-chinh": _label_entry(later, [400, 500]),
            "muse-phu": _label_entry(later, [10, 20]),
        }))
        summary2 = self.summary(now=later)
        keys = [a["key"] for a in summary2["alerts"]]
        self.assertNotIn("dual-fetch", keys)
        ui_store.update_alert_state(self.root, [summary2], later)
        cleared = [e for e in self.alert_events()
                   if e["kind"] == "cleared" and e["key"] == "dual-fetch"]
        self.assertEqual(len(cleared), 1)

    def test_unknown_label_counts_with_note(self):
        self.write_fetch_state(_fetch_state(self.now, {
            "muse-chinh": _label_entry(self.now, [10, 20]),
            "nhan-la": _label_entry(self.now, [15, 25]),
        }))
        summary = self.summary()
        self.assertIn("dual-fetch",
                      [a["key"] for a in summary["alerts"]])
        open_list = ui_store.open_alerts(self.root, [summary], self.now)
        text = [a for a in open_list if a["key"] == "dual-fetch"][0]["text"]
        self.assertIn("chưa có trong danh sách tài khoản", text)

    def test_stored_event_text_carries_only_ids(self):
        # S16: văn bản lưu trữ chỉ mang account_id.
        self.write_accounts({
            "muse-chinh": {"display_name": "Muse <script>alert(1)</script>",
                           "notes": "", "created_at": ""},
            "muse-phu": {"display_name": "Muse phụ", "notes": "",
                         "created_at": ""},
        })
        self._two_labels()
        ui_store.update_alert_state(self.root, [self.summary()], self.now)
        raised = [e for e in self.alert_events()
                  if e["kind"] == "raised" and e["key"] == "dual-fetch"]
        self.assertEqual(len(raised), 1)
        self.assertNotIn("<script>", raised[0]["text"])
        self.assertIn("muse-chinh", raised[0]["text"])

    def test_rendered_html_escapes_account_name(self):
        # Checklist §13 #12: tên tài khoản chứa script -> escape.
        self.write_accounts({
            "muse-chinh": {"display_name": "Muse <script>alert(1)</script>",
                           "notes": "", "created_at": ""},
            "muse-phu": {"display_name": "Muse phụ", "notes": "",
                         "created_at": ""},
        })
        self._two_labels()
        cookie, _csrf = self.login()
        html = self.get("/", cookie, query={"tab": ["alerts"]}).body.decode()
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_dashboard_html_wording(self):
        # Checklist §13 #10: đọc giao diện, không chỉ đọc code.
        self._two_labels()
        cookie, _csrf = self.login()
        html = self.get("/", cookie).body.decode()
        self.assertIn("Có thể 2 tài khoản đang cùng lấy tin", html)
        self.assertIn("nhãn tự khai gần đây", html)
        for banned in ("Đã phát hiện 2 tài khoản", "đang lấy trộm",
                       "Chắc chắn trùng lấy"):
            self.assertNotIn(banned, html)

    def test_alerts_tab_ack_hint_mentions_24h(self):
        self._two_labels()
        cookie, _csrf = self.login()
        html = self.get("/", cookie, query={"tab": ["alerts"]}).body.decode()
        self.assertIn("trong 24h, trùng lấy mới cũng bị ẩn", html)


class TestDualFetchHide(DualFetchFixture):
    def _two_labels(self):
        self.write_fetch_state(_fetch_state(self.now, {
            "muse-chinh": _label_entry(self.now, [10, 20]),
            "muse-phu": _label_entry(self.now, [15, 25]),
        }))

    def test_hidden_during_transfer_step_ge_4(self):
        # Checklist §13 #8: ẩn ở tầng hiển thị, giữ since/lịch sử.
        self._two_labels()
        record = _transfer_record(self.now, current_step=4)
        self.write_transfers({record["transfer_id"]: record})
        summary = self.summary()
        self.assertIn("dual-fetch",
                      [a["key"] for a in summary["alerts"]])
        ui_store.update_alert_state(self.root, [summary], self.now)
        state_before = json.loads(
            (self.root / "ui-config" / "alert_state.json").read_text())
        since_before = state_before["bot-a"]["dual-fetch"]["since"]
        open_list = ui_store.open_alerts(self.root, [summary], self.now)
        self.assertEqual(
            [a for a in open_list if a["key"] == "dual-fetch"], [])
        self.assertEqual(ui_store.count_unseen_alerts(
            self.root, [summary], self.now), 0)
        # Không sinh sự kiện cleared giả.
        self.assertEqual(
            [e for e in self.alert_events() if e["kind"] == "cleared"], [])
        state_after = json.loads(
            (self.root / "ui-config" / "alert_state.json").read_text())
        self.assertEqual(state_after["bot-a"]["dual-fetch"]["since"],
                         since_before)

    def test_hidden_line_on_detail_page(self):
        self._two_labels()
        record = _transfer_record(self.now, current_step=5)
        self.write_transfers({record["transfer_id"]: record})
        cookie, _csrf = self.login()
        html = self.get("/bots/bot-a", cookie).body.decode()
        self.assertIn("đang tạm ẩn", html)

    def test_third_label_still_alerts(self):
        self.write_fetch_state(_fetch_state(self.now, {
            "muse-chinh": _label_entry(self.now, [10, 20]),
            "muse-phu": _label_entry(self.now, [15, 25]),
            "muse-ba": _label_entry(self.now, [12, 22]),
        }))
        record = _transfer_record(self.now, current_step=5)
        self.write_transfers({record["transfer_id"]: record})
        summary = self.summary()
        open_list = ui_store.open_alerts(self.root, [summary], self.now)
        self.assertEqual(
            len([a for a in open_list if a["key"] == "dual-fetch"]), 1)

    def test_before_step_4_no_hide(self):
        self._two_labels()
        record = _transfer_record(self.now, current_step=2)
        self.write_transfers({record["transfer_id"]: record})
        summary = self.summary()
        open_list = ui_store.open_alerts(self.root, [summary], self.now)
        self.assertEqual(
            len([a for a in open_list if a["key"] == "dual-fetch"]), 1)

    def test_step_8_done_no_hide(self):
        self._two_labels()
        record = _transfer_record(self.now, current_step=8, step8_done=True)
        self.write_transfers({record["transfer_id"]: record})
        summary = self.summary()
        open_list = ui_store.open_alerts(self.root, [summary], self.now)
        self.assertEqual(
            len([a for a in open_list if a["key"] == "dual-fetch"]), 1)

    def test_old_label_from_both_sources_counts(self):
        # Nhãn cũ lấy theo cả from_account_id + from_label_at_start.
        self.write_fetch_state(_fetch_state(self.now, {
            "nhan-cu-registry": _label_entry(self.now, [10, 20]),
            "muse-phu": _label_entry(self.now, [15, 25]),
        }))
        record = _transfer_record(
            self.now, current_step=5, from_id="muse-khac",
            from_label="nhan-cu-registry")
        self.write_transfers({record["transfer_id"]: record})
        summary = self.summary()
        open_list = ui_store.open_alerts(self.root, [summary], self.now)
        self.assertEqual(
            [a for a in open_list if a["key"] == "dual-fetch"], [])


class TestDualFetchAckExpiry(DualFetchFixture):
    def _setup_ack(self, ack_age_seconds):
        now = self.now
        self.write_fetch_state(_fetch_state(now, {
            "muse-chinh": _label_entry(now, [10, 20]),
            "muse-phu": _label_entry(now, [15, 25]),
        }))
        since = now - ack_age_seconds - 3600
        acked_at = now - ack_age_seconds
        (self.root / "ui-config" / "alert_state.json").write_text(
            json.dumps({"bot-a": {"dual-fetch": {
                "since": since, "text": "x"}}}))
        (self.root / "ui-config" / "alert_acks.json").write_text(
            json.dumps({"bot-a": {"dual-fetch": acked_at}}))
        (self.root / "ui-config" / "alert_seen.json").write_text(
            json.dumps({"bot-a": {"dual-fetch": acked_at}}))
        return since

    def test_ack_expired_after_24h_reappears(self):
        # Checklist §13 #9: giả lập mốc ack quá 24h.
        since = self._setup_ack(25 * 3600)
        summary = self.summary()
        open_list = ui_store.open_alerts(self.root, [summary], self.now)
        shown = [a for a in open_list if a["key"] == "dual-fetch"]
        self.assertEqual(len(shown), 1)
        self.assertEqual(shown[0]["since"], since)
        self.assertGreaterEqual(
            ui_store.count_unseen_alerts(self.root, [summary], self.now), 1)
        # Không sinh sự kiện mới.
        self.assertEqual(self.alert_events(), [])

    def test_ack_within_24h_still_hidden(self):
        self._setup_ack(3600)
        summary = self.summary()
        open_list = ui_store.open_alerts(self.root, [summary], self.now)
        self.assertEqual(
            [a for a in open_list if a["key"] == "dual-fetch"], [])
        self.assertEqual(ui_store.count_unseen_alerts(
            self.root, [summary], self.now), 0)

    def test_other_key_ack_not_expired(self):
        # Ack khóa khác không bị ảnh hưởng bởi luật 24h.
        self._setup_ack(25 * 3600)
        (self.root / "ui-config" / "alert_acks.json").write_text(json.dumps({
            "bot-a": {"dual-fetch": self.now - 25 * 3600,
                      "stale": self.now - 25 * 3600}}))
        (self.root / "ui-config" / "alert_state.json").write_text(json.dumps({
            "bot-a": {"dual-fetch": {"since": self.now - 26 * 3600,
                                     "text": "x"},
                      "stale": {"since": self.now - 26 * 3600,
                                "text": "y"}}}))
        summary = self.summary()
        summary["alerts"] = [{"key": "stale", "level": "yellow",
                              "text": "Chưa lấy được tin mới hơn 5 phút"}]
        open_list = ui_store.open_alerts(self.root, [summary], self.now)
        self.assertEqual(open_list, [])


class TestLabelDisplayStates(DualFetchFixture):
    def test_no_data_gateway_old(self):
        self.write_fetch_state({"bot-a": {"served_seq": 0}})
        cookie, _csrf = self.login()
        html = self.get("/bots/bot-a", cookie).body.decode()
        self.assertIn("chưa có dữ liệu nhãn (gateway chưa nâng cấp)", html)
        self.assertNotIn("Lượt không nhãn", html)

    def test_unlabelled_only_state(self):
        self.write_fetch_state(_fetch_state(
            self.now, {},
            unlabelled=_label_entry(self.now, [12, 22], count=5)))
        cookie, _csrf = self.login()
        html = self.get("/bots/bot-a", cookie).body.decode()
        self.assertIn("lấy không kèm nhãn", html)
        self.assertIn("Lượt không nhãn: 5 lượt", html)

    def test_labels_state_with_names_and_counts(self):
        self.write_fetch_state(_fetch_state(
            self.now, {
                "muse-chinh": _label_entry(self.now, [10, 20], count=31),
                "muse-phu": _label_entry(self.now, [15, 25], count=7),
            },
            unlabelled=_label_entry(self.now, [12], count=2)))
        cookie, _csrf = self.login()
        html = self.get("/bots/bot-a", cookie).body.decode()
        self.assertIn("Lượt lấy gần đây", html)
        self.assertIn("Muse chính", html)
        self.assertIn("31 lượt", html)
        self.assertIn("Lượt không nhãn: 2 lượt", html)

    def test_unlabelled_line_only_when_field_exists(self):
        self.write_fetch_state(_fetch_state(
            self.now, {"muse-chinh": _label_entry(self.now, [10, 20])}))
        cookie, _csrf = self.login()
        html = self.get("/bots/bot-a", cookie).body.decode()
        self.assertNotIn("Lượt không nhãn", html)

    def test_single_label_mismatch_info_line(self):
        # S6: 1 nhãn lệch chủ quản -> dòng thông tin, không phải đỏ.
        self.write_fetch_state(_fetch_state(
            self.now, {"muse-phu": _label_entry(self.now, [10, 20])}))
        cookie, _csrf = self.login()
        html = self.get("/bots/bot-a", cookie).body.decode()
        self.assertIn("Nhãn lấy tin gần nhất: muse-phu", html)
        self.assertIn("khác tài khoản quản lý ghi trên nhãn", html)
        self.assertIn("Nhãn tự khai, chỉ để đối chiếu", html)

    def test_single_label_matches_owner_no_line(self):
        self.write_fetch_state(_fetch_state(
            self.now, {"muse-chinh": _label_entry(self.now, [10, 20])}))
        cookie, _csrf = self.login()
        html = self.get("/bots/bot-a", cookie).body.decode()
        self.assertNotIn("khác tài khoản quản lý ghi trên nhãn", html)


if __name__ == "__main__":
    unittest.main()
