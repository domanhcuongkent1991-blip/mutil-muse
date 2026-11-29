#!/usr/bin/env python3
"""Test wizard chuyển bot (doc 09 §4, F26/MA7) qua UiApp.handle.

Bao phủ checklist §13: #14–#17, #19–#30 (phần wizard), #32, #34, #18
(ma trận nhãn + 2 nhóm trả lời + group_id). #5 đầy đủ (gateway thật +
2 fetcher mô phỏng) và #4 (UC-47) KHÔNG kiểm chứng được ở tầng UI —
ghi PENDING trong báo cáo. unittest, stdlib-only, không secret thật.
"""

import json
import re
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

from pc.ui import transfers, ui_app, ui_auth, ui_store

PASSWORD = "mat-khau-gia-123"


def _iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def _label_entry(now, offsets, count=30):
    stamps = [_iso(now - off) for off in offsets]
    return {"first_seen_at": stamps[-1] if stamps else _iso(now),
            "last_seen_at": stamps[0] if stamps else _iso(now),
            "fetch_count": count, "recent_seen_at": stamps}


def _fetch_entry(now, labels, fetch_count=50):
    return {"fetch_count": fetch_count, "last_fetch_at": _iso(now),
            "served_seq": 0, "fetch_labels": labels}


def _queue_row(seq, epoch, text, chat_id="o1", sender_id="o1",
               event_id=None, raw=None):
    record = {"chat_id": chat_id, "chat_title": "DM",
              "sender_id": sender_id, "sender_name": "Chủ nhân",
              "text": text, "event_id": event_id or ("ev%d" % seq),
              "received_at": _iso(epoch)}
    if raw is not None:
        record["raw"] = raw
    return {"seq": seq, "received_at": _iso(epoch),
            "event_id": event_id or ("ev%d" % seq), "record": record}


def _reply_row(reply_key, epoch, event_key, status="sent", group_id=None):
    row = {"reply_key": reply_key, "bot_id": "bot-a", "chat_id": "o1",
           "chat_title": None, "in_reply_to_event_key": event_key,
           "sent_at": _iso(epoch), "status": status, "message_id": "m1",
           "kind": "text", "text_full": "trả lời", "caption": None,
           "retry_count": 0}
    if group_id is not None:
        row["group_id"] = group_id
    return row


def _zalo_dm_raw(chat_id="o1"):
    return {"message": {"chat": {"id": chat_id, "chat_type": "PRIVATE"},
                        "from": {"id": chat_id}}}


def _zalo_group_raw():
    return {"message": {"chat": {"id": "grp1", "chat_type": "GROUP"},
                        "from": {"id": "o1"}}}


def _telegram_dm_raw():
    return {"message": {"chat": {"id": 123, "type": "private"},
                        "from": {"id": 123}}}


class WizardFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "config").mkdir()
        (self.root / "secrets").mkdir()
        (self.root / "data" / "bot-a").mkdir(parents=True)
        (self.root / "data" / "bot-b").mkdir(parents=True)
        (self.root / "ui-config").mkdir()
        now = time.time()
        self.write_registry({
            "bot-a": {"bot_id": "bot-a", "platform": "zalo",
                      "display_name": "Bot A", "enabled": True,
                      "paused": False, "owner_account": "tai-khoan-x",
                      "awaiting_muse_sync": False,
                      "token_pending_verification": False},
            "bot-b": {"bot_id": "bot-b", "platform": "telegram",
                      "display_name": "Bot B", "enabled": True,
                      "paused": False, "owner_account": "tai-khoan-x",
                      "awaiting_muse_sync": False,
                      "token_pending_verification": False},
        })
        self.write_config("bot-a", "zalo", "Bot A")
        self.write_config("bot-b", "telegram", "Bot B")
        self.write_allowlist("bot-a", ["o1"])
        self.write_allowlist("bot-b", ["o1"])
        self.write_state("bot-a", now)
        self.write_state("bot-b", now)
        self.write_queue("bot-a", [])
        self.write_queue("bot-b", [])
        self.write_replies("bot-a", [])
        self.write_replies("bot-b", [])
        self.write_fetch_state({"version": 1, "bots": {
            "bot-a": _fetch_entry(now, {}, fetch_count=5),
            "bot-b": _fetch_entry(now, {}, fetch_count=5)}})
        self.write_accounts({
            "tai-khoan-x": {"display_name": "Tài khoản X", "notes": "",
                           "created_at": _iso(now)},
            "tai-khoan-y": {"display_name": "Tài khoản Y", "notes": "",
                           "created_at": _iso(now)}})
        self.write_capability("bot-a", "123456")
        self.write_capability("bot-b", "777888")
        hashed = ui_auth.hash_password(PASSWORD, n=2 ** 10, r=8, p=1)
        (self.root / "ui-config" / "password.hash").write_text(hashed + "\n")
        (self.root / "ui-config" / "platform_endpoints.json").write_text(
            json.dumps({"zalo": "http://127.0.0.1:9",
                        "telegram": "http://127.0.0.1:9"}))
        self.unit_calls = []
        self.gateway_status = "active"
        self.app = ui_app.UiApp(
            self.root,
            unit_runner=self._fake_runner,
            unit_status_fn=lambda bot_id: "active",
            tailscale_fn=lambda: {"up": True, "ip": "100.64.0.5"},
            log_fn=lambda bot_id, limit=50: [],
            verify_fn=lambda p, u, t: (True, {"id": "999", "name": "Bot",
                                              "username": None}),
            gateway_status_fn=lambda: self.gateway_status)
        self.cookie, self.csrf = self.login()

    def _fake_runner(self, action, bot_id):
        self.unit_calls.append((action, bot_id))
        return 0, "ok"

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
        state = {"token_state": "ok", "last_poll_ok": True,
                 "last_poll_at": _iso(now - 30),
                 "updated_at": _iso(now - 30),
                 "queue_latest_seq": 10, "consec_err": 0,
                 "last_error_class": None}
        state.update(overrides)
        (self.root / "data" / bot_id / "state.json").write_text(
            json.dumps(state), encoding="utf-8")

    def write_queue(self, bot_id, rows):
        (self.root / "data" / bot_id / "queue.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
            encoding="utf-8")

    def append_queue(self, bot_id, row):
        path = self.root / "data" / bot_id / "queue.jsonl"
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    def write_replies(self, bot_id, rows):
        (self.root / "data" / bot_id / "replies.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
            encoding="utf-8")

    def append_reply(self, bot_id, row):
        path = self.root / "data" / bot_id / "replies.jsonl"
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    def write_fetch_state(self, payload):
        (self.root / "gateway-fetch-state.json").write_text(
            json.dumps(payload), encoding="utf-8")

    def write_accounts(self, accounts):
        (self.root / "ui-config" / "accounts.json").write_text(
            json.dumps({"accounts": accounts}), encoding="utf-8")

    def write_capability(self, bot_id, platform_bot_id):
        (self.root / "data" / bot_id / "capability.json").write_text(
            json.dumps({"id": platform_bot_id, "name": "Bot"}),
            encoding="utf-8")

    def read_transfers(self):
        return ui_store.read_transfers(self.root)

    def read_transfer(self, transfer_id=None):
        data = self.read_transfers().get("transfers") or {}
        if transfer_id is not None:
            return data.get(transfer_id)
        records = list(data.values())
        return records[0] if records else None

    def read_log(self):
        return ui_store.read_transfer_log(self.root)

    def log_kinds(self):
        return [event.get("kind") for event in self.read_log()]

    # -- request helpers ---------------------------------------------------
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
        csrf_token = re.search(rb'name="csrf_token" value="([^"]+)"',
                               resp.body).group(1).decode()
        return session_cookie, csrf_token

    def get(self, path):
        return self.app.handle(self.request(
            "GET", path, headers={"Cookie": self.cookie}))

    def post(self, path, form):
        payload = dict(form)
        payload.setdefault("csrf_token", self.csrf)
        return self.app.handle(self.request(
            "POST", path, form=payload, headers={"Cookie": self.cookie}))

    # -- wizard drivers ----------------------------------------------------
    def start_transfer(self, bot_id="bot-a", from_id="tai-khoan-x",
                       to_id="tai-khoan-y"):
        resp = self.post("/bots/%s/transfer/start" % bot_id,
                         {"from_account_id": from_id or "",
                          "to_account_id": to_id or ""})
        self.assertEqual(resp.status, 302, resp.body[:300])
        record = self.read_transfer()
        self.assertIsNotNone(record)
        return record

    def step_post(self, bot_id, record, step, **fields):
        form = {"transfer_id": record["transfer_id"],
                "revision": str(record["revision"]),
                "step": str(step)}
        form.update(fields)
        resp = self.post("/bots/%s/transfer/step" % bot_id, form)
        return resp

    def advance_to_step(self, bot_id, target_step, record=None,
                        pending_choice="all_done"):
        """Đi qua các mốc 1..target-1 bằng field hợp lệ. Trả record mới."""
        if record is None:
            record = self.start_transfer(bot_id)
        now = time.time()
        # Mốc 1: lặng-fetch — lần fetch cuối đã cũ.
        if target_step > 1:
            self.write_fetch_state({"version": 1, "bots": {
                bot_id: _fetch_entry(now - 300, {}, fetch_count=5)}})
            resp = self.step_post(bot_id, record, 1, confirm="yes")
            self.assertEqual(resp.status, 302, resp.body[:300])
            record = self.read_transfer(record["transfer_id"])
        if target_step > 2:
            fields = {"cursor": "10", "pending_choice": pending_choice,
                      "pending_count": "0"}
            resp = self.step_post(bot_id, record, 2, **fields)
            self.assertEqual(resp.status, 302, resp.body[:300])
            record = self.read_transfer(record["transfer_id"])
        if target_step > 3:
            capability = ui_store.capability_bot_id(
                ui_store.read_capability(self.root, bot_id))
            resp = self.step_post(bot_id, record, 3,
                                  bot_code=str(capability))
            self.assertEqual(resp.status, 302, resp.body[:300])
            record = self.read_transfer(record["transfer_id"])
        if target_step > 4:
            resp = self.step_post(bot_id, record, 4, confirm="yes")
            self.assertEqual(resp.status, 302, resp.body[:300])
            record = self.read_transfer(record["transfer_id"])
        if target_step > 5:
            fields = {"history_choice": "with_history",
                      "copy_cursor": "yes", "copy_ledger": "yes",
                      "copy_history": "yes", "copy_memory": "yes",
                      "copy_allowlist": "yes", "copy_prompt": "yes",
                      "accounting_choice": "copied", "cursor_step5": "10"}
            resp = self.step_post(bot_id, record, 5, **fields)
            self.assertEqual(resp.status, 302, resp.body[:300])
            record = self.read_transfer(record["transfer_id"])
        if target_step > 6:
            resp = self.step_post(bot_id, record, 6)
            self.assertEqual(resp.status, 302, resp.body[:300])
            record = self.read_transfer(record["transfer_id"])
            # Lùi mốc bắt đầu mốc 7 để dấu vết nhãn "vừa thấy" trong
            # test nằm sau mốc bắt đầu (đúng ngữ nghĩa R3).
            self.backdate_step7(record, seconds=60)
            record = self.read_transfer(record["transfer_id"])
        return record

    def backdate_step7(self, record, seconds=60):
        """Lùi step7_started_at về quá khứ (không tăng revision)."""
        data = self.read_transfers()
        rec = data["transfers"][record["transfer_id"]]
        rec["step7_started_at"] = _iso(time.time() - seconds)
        transfers.write_transfers_data(self.root, data)

    def setup_step7_pass(self, bot_id, record, raw="default", groups=1,
                         group_id="g1", marker_text=None):
        """Dựng đủ bằng chứng để mốc 7 đạt qua tầng sync: nhãn đích
        thấy sau lúc bắt đầu, tin test DM chứa mã, N nhóm trả lời.
        ``raw="default"`` -> raw DM Zalo; ``raw=None`` -> không có raw.
        """
        now = time.time()
        marker = record["step7_marker"]
        self.assertTrue(marker)
        labels = {"tai-khoan-y": _label_entry(now, [5, 30])}
        self.write_fetch_state({"version": 1, "bots": {
            bot_id: _fetch_entry(now, labels, fetch_count=99)}})
        text = marker_text or ("mã test %s" % marker)
        event_id = "ev-marker"
        self.append_queue(bot_id, _queue_row(
            50, now, text, event_id=event_id,
            raw=_zalo_dm_raw() if raw == "default" else raw))
        event_key = "%s__%s" % (bot_id, event_id)
        for index in range(groups):
            self.append_reply(bot_id, _reply_row(
                "r%d" % index, now, event_key,
                group_id=group_id if groups == 1 else "g%d" % index))
        return event_key


class TestTransferStart(WizardFixture):
    def test_start_creates_full_schema_record(self):
        record = self.start_transfer()
        self.assertTrue(record["transfer_id"].startswith("tr-bot-a-"))
        self.assertEqual(record["status"], "active")
        self.assertEqual(record["current_step"], 1)
        self.assertEqual(record["revision"], 1)
        self.assertEqual(record["from_account_id"], "tai-khoan-x")
        self.assertEqual(record["from_label_at_start"], "tai-khoan-x")
        self.assertEqual(record["to_account_id"], "tai-khoan-y")
        self.assertEqual(record["steps"]["0"]["status"], "done")
        self.assertEqual(record["steps"]["1"]["status"], "current")
        for key in ("history_choice", "cursor_step2", "cursor_step5",
                    "pending_reply_choice", "pending_count",
                    "history_keep_decision", "step7_started_at",
                    "step7_marker", "rollback_reason", "cancel_reason"):
            self.assertIn(key, record)
        self.assertIn("step_done", self.log_kinds())
        path = self.root / "ui-config" / "transfers.json"
        import stat as stat_mod
        self.assertEqual(stat_mod.S_IMODE(path.stat().st_mode), 0o600)

    def test_start_appends_started_event_with_from_to(self):
        # N3: tạo luồng ghi sự kiện `started` kèm from/to, trước sự
        # kiện `step_done` mốc 0.
        record = self.start_transfer()
        events = self.read_log()
        started = [e for e in events if e.get("kind") == "started"]
        self.assertEqual(len(started), 1)
        self.assertEqual(started[0]["transfer_id"], record["transfer_id"])
        self.assertEqual(started[0]["from_account_id"], "tai-khoan-x")
        self.assertEqual(started[0]["to_account_id"], "tai-khoan-y")
        self.assertEqual(started[0]["detail"]["from"], "tai-khoan-x")
        self.assertEqual(started[0]["detail"]["to"], "tai-khoan-y")
        self.assertEqual(events[0]["kind"], "started")
        self.assertEqual(events[1]["kind"], "step_done")
        self.assertEqual(events[1]["step"], 0)

    def test_start_rejects_unknown_destination(self):
        resp = self.post("/bots/bot-a/transfer/start",
                         {"from_account_id": "tai-khoan-x",
                          "to_account_id": "khong-co"})
        self.assertEqual(resp.status, 200)
        self.assertIn("phải có sẵn trong danh sách".encode(), resp.body)
        self.assertIsNone(self.read_transfer())

    def test_start_rejects_same_from_and_to(self):
        resp = self.post("/bots/bot-a/transfer/start",
                         {"from_account_id": "tai-khoan-y",
                          "to_account_id": "tai-khoan-y"})
        self.assertEqual(resp.status, 200)
        self.assertIn("phải khác tài khoản cũ".encode(), resp.body)

    def test_second_transfer_blocked(self):
        self.start_transfer()
        resp = self.post("/bots/bot-a/transfer/start",
                         {"from_account_id": "tai-khoan-x",
                          "to_account_id": "tai-khoan-y"})
        self.assertEqual(resp.status, 200)
        self.assertIn("đang chuyển dở".encode(), resp.body)
        self.assertEqual(len(self.read_transfers()["transfers"]), 1)

    def test_start_form_prefills_current_owner(self):
        resp = self.get("/bots/bot-a/transfer")
        self.assertEqual(resp.status, 200)
        self.assertIn(b"tai-khoan-x", resp.body)
        self.assertIn("Bắt đầu chuyển".encode(), resp.body)

    def test_unlabelled_bot_start(self):
        # G1 (21/11): from=null nay bi chan — wizard khong mo tu "chua
        # gan"; xem THIET-KE-DOT-1-21-11.md §G1.
        registry = self.read_registry()
        registry["bots"]["bot-a"]["owner_account"] = None
        self.write_registry(registry["bots"])
        resp = self.post("/bots/bot-a/transfer/start",
                         {"from_account_id": "",
                          "to_account_id": "tai-khoan-y"})
        self.assertEqual(resp.status, 200)
        self.assertIn("Bot chưa gắn tài khoản nào".encode(), resp.body)
        self.assertIsNone(self.read_transfer())

    def test_start_rejects_unlabelled_from(self):
        # G1 (21/11): POST from=null bi chan o tang server — khong tao
        # record, khong ghi su kien `started`; xem
        # THIET-KE-DOT-1-21-11.md §G1.
        registry = self.read_registry()
        registry["bots"]["bot-a"]["owner_account"] = None
        self.write_registry(registry["bots"])
        resp = self.post("/bots/bot-a/transfer/start",
                         {"from_account_id": "",
                          "to_account_id": "tai-khoan-y"})
        self.assertEqual(resp.status, 200)
        self.assertIn("Bot chưa gắn tài khoản nào".encode(), resp.body)
        self.assertIn(b"/bots/bot-a/edit", resp.body)
        self.assertIsNone(self.read_transfer())
        self.assertNotIn("started", self.log_kinds())

    def test_transfer_page_unlabelled_shows_guide_not_form(self):
        # G1 (21/11): GET trang bat dau khi bot chua gan -> trang huong
        # dan, khong co form chuyen bot; xem THIET-KE-DOT-1-21-11.md §G1.
        registry = self.read_registry()
        registry["bots"]["bot-a"]["owner_account"] = None
        self.write_registry(registry["bots"])
        resp = self.get("/bots/bot-a/transfer")
        self.assertEqual(resp.status, 200)
        self.assertIn("Bot chưa gắn tài khoản nào".encode(), resp.body)
        self.assertIn(b"/bots/bot-a/edit", resp.body)
        self.assertNotIn(b"/bots/bot-a/transfer/start", resp.body)
        self.assertNotIn("Bắt đầu chuyển".encode(), resp.body)

    def test_start_with_label_still_works(self):
        # G1 (21/11): hoi quy — bot da gan van mo wizard nhu cu.
        record = self.start_transfer()
        self.assertEqual(record["from_account_id"], "tai-khoan-x")
        self.assertEqual(record["to_account_id"], "tai-khoan-y")


class TestStepGuards(WizardFixture):
    def test_jump_ahead_rejected(self):
        # §13 #15: gọi thẳng endpoint mốc sau -> từ chối.
        record = self.start_transfer()
        resp = self.step_post("bot-a", record, 3, bot_code="123456")
        self.assertEqual(resp.status, 200)
        self.assertIn("chưa mở".encode(), resp.body)
        fresh = self.read_transfer(record["transfer_id"])
        self.assertEqual(fresh["current_step"], 1)
        self.assertEqual(fresh["revision"], record["revision"])

    def test_revisit_done_step_rejected(self):
        record = self.advance_to_step("bot-a", 2)
        resp = self.step_post("bot-a", record, 1, confirm="yes")
        self.assertEqual(resp.status, 200)
        self.assertIn("cấm quay lại sửa".encode(), resp.body)

    def test_revision_mismatch_rejected(self):
        # §13 #28.
        record = self.start_transfer()
        stale = dict(record)
        stale["revision"] = record["revision"] + 5
        resp = self.step_post("bot-a", stale, 1, confirm="yes")
        self.assertEqual(resp.status, 409)
        self.assertIn("Trang đã cũ".encode(), resp.body)
        fresh = self.read_transfer(record["transfer_id"])
        self.assertEqual(fresh["current_step"], 1)

    def test_get_does_not_change_state(self):
        # §13 #19 (một phần): GET làm tươi không đổi trạng thái.
        record = self.advance_to_step("bot-a", 7)
        before = self.read_transfer(record["transfer_id"])
        for _ in range(3):
            resp = self.get("/bots/bot-a/transfer")
            self.assertEqual(resp.status, 200)
        after = self.read_transfer(record["transfer_id"])
        self.assertEqual(before["revision"], after["revision"])
        self.assertEqual(before["step7_marker"], after["step7_marker"])
        self.assertEqual(before["step7_started_at"],
                         after["step7_started_at"])
        self.assertEqual(before["last_progress_at"],
                         after["last_progress_at"])


class TestStepsOneToFive(WizardFixture):
    def test_step1_quiet_gate_blocks_recent_fetch(self):
        # 2.11 (21/11): cong lang-fetch nay xet theo nhan cu 5 phut,
        # khong theo moc chung 90 giay.
        record = self.start_transfer()
        now = time.time()
        labels = {"tai-khoan-x": _label_entry(now, [60, 120])}
        self.write_fetch_state({"version": 1, "bots": {
            "bot-a": _fetch_entry(now, labels, fetch_count=5)}})
        resp = self.step_post("bot-a", record, 1, confirm="yes")
        self.assertEqual(resp.status, 200)
        self.assertIn("tai-khoan-x".encode(), resp.body)
        self.assertIn("vẫn đang lấy tin".encode(), resp.body)
        self.assertEqual(
            self.read_transfer(record["transfer_id"])["current_step"], 1)

    def test_step1_blocked_by_old_label_only(self):
        # 2.11 (21/11): nhan cu lay cach day 60 s thi chan moc 1, du
        # nhan dich moi lay cach day 10 s.
        record = self.start_transfer()
        now = time.time()
        labels = {"tai-khoan-x": _label_entry(now, [60, 120]),
                  "tai-khoan-y": _label_entry(now, [10, 70])}
        self.write_fetch_state({"version": 1, "bots": {
            "bot-a": _fetch_entry(now, labels, fetch_count=5)}})
        resp = self.step_post("bot-a", record, 1, confirm="yes")
        self.assertEqual(resp.status, 200)
        self.assertIn("tai-khoan-x".encode(), resp.body)
        self.assertIn("vẫn đang lấy tin".encode(), resp.body)
        self.assertEqual(
            self.read_transfer(record["transfer_id"])["current_step"], 1)

    def test_step1_passes_when_only_dest_label_recent(self):
        # 2.11 (21/11): nhan cu vang >5 phut, chi nhan dich lay gan
        # day -> moc 1 CHO QUA (fetcher dich khong chan duoc nua).
        record = self.start_transfer()
        now = time.time()
        labels = {"tai-khoan-x": _label_entry(now, [400, 500]),
                  "tai-khoan-y": _label_entry(now, [10, 70])}
        self.write_fetch_state({"version": 1, "bots": {
            "bot-a": _fetch_entry(now, labels, fetch_count=5)}})
        resp = self.step_post("bot-a", record, 1, confirm="yes")
        self.assertEqual(resp.status, 302, resp.body[:300])

    def test_step1_blocked_by_unlabelled_recent(self):
        # 2.11 (21/11): khong nhan cu nao gan day nhung co luot
        # `unlabelled` cach day 60 s -> moc 1 BI CHAN (fail-closed).
        record = self.start_transfer()
        now = time.time()
        entry = {"fetch_count": 50, "last_fetch_at": _iso(now),
                 "served_seq": 0, "fetch_labels": {},
                 "unlabelled": {"last_seen_at": _iso(now - 60),
                                "fetch_count": 3}}
        self.write_fetch_state({"version": 1, "bots": {"bot-a": entry}})
        resp = self.step_post("bot-a", record, 1, confirm="yes")
        self.assertEqual(resp.status, 200)
        self.assertIn("không ghi nhãn".encode(), resp.body)
        self.assertEqual(
            self.read_transfer(record["transfer_id"])["current_step"], 1)

    def test_step1_passes_with_note_when_no_label_data(self):
        # 2.11 (21/11): fetch-state khong co truong nhan nao (gateway
        # cu, `no_data`) -> moc 1 CHO QUA kem ghi chu noi bat, khong
        # chan cung.
        record = self.start_transfer()
        now = time.time()
        entry = {"fetch_count": 50, "last_fetch_at": _iso(now - 10),
                 "served_seq": 0}
        self.write_fetch_state({"version": 1, "bots": {"bot-a": entry}})
        resp = self.get("/bots/bot-a/transfer")
        self.assertIn("Không đo được nhãn lấy tin".encode(), resp.body)
        resp = self.step_post("bot-a", record, 1, confirm="yes")
        self.assertEqual(resp.status, 302, resp.body[:300])
        events = [e for e in self.read_log()
                  if e.get("kind") == "step_done" and e.get("step") == 1]
        self.assertEqual(len(events), 1)
        self.assertIn("Không đo được nhãn lấy tin",
                      events[0]["detail"].get("note", ""))

    def test_step1_gateway_unmeasured_passes_with_note(self):
        # §13 #29: không đo được gateway -> qua bằng xác nhận + ghi chú.
        self.gateway_status = "unknown"
        record = self.start_transfer()
        resp = self.step_post("bot-a", record, 1, confirm="yes")
        self.assertEqual(resp.status, 302)
        events = [e for e in self.read_log()
                  if e.get("kind") == "step_done" and e.get("step") == 1]
        self.assertEqual(len(events), 1)
        self.assertIn("Không đo được trạng thái unit gateway",
                      events[0]["detail"].get("note", ""))

    def test_step1_gateway_inactive_blocked(self):
        # I5 (doc 09 §4.3 mốc 1, §13 #29; quyết parent 16/11/2026):
        # đo được unit gateway inactive thì KHÔNG cho qua — chỉ đường
        # "không đo được" mới cho qua bằng xác nhận của chủ nhân.
        self.gateway_status = "inactive"
        record = self.start_transfer()
        resp = self.step_post("bot-a", record, 1, confirm="yes")
        self.assertEqual(resp.status, 200)
        self.assertIn("không active".encode(), resp.body)
        fresh = self.read_transfer(record["transfer_id"])
        self.assertEqual(fresh["current_step"], 1)
        events = [e for e in self.read_log()
                  if e.get("kind") == "step_done" and e.get("step") == 1]
        self.assertEqual(events, [])

    def test_step1_page_inactive_says_cannot_complete(self):
        # I5: trang mốc 1 khi gateway inactive nói rõ không hoàn tất
        # được, không còn câu "chỉ dựa vào xác nhận".
        self.gateway_status = "inactive"
        self.start_transfer()
        resp = self.get("/bots/bot-a/transfer")
        self.assertIn("Không hoàn tất được mốc này".encode(), resp.body)
        self.assertNotIn("Chỉ dựa vào xác nhận".encode(), resp.body)

    def test_step1_page_says_unit_gateway_active(self):
        record = self.start_transfer()
        resp = self.get("/bots/bot-a/transfer")
        self.assertIn("unit gateway đang active".encode(), resp.body)
        self.assertNotIn("gateway đang phục vụ".encode(), resp.body)

    def test_step2_requires_pending_count_for_choice_ii(self):
        record = self.advance_to_step("bot-a", 2)
        resp = self.step_post("bot-a", record, 2, cursor="10",
                              pending_choice="to_new_account",
                              pending_count="abc")
        self.assertEqual(resp.status, 200)
        self.assertIn("Số tin tồn".encode(), resp.body)

    def test_step2_cursor_beyond_latest_warns_but_passes(self):
        record = self.advance_to_step("bot-a", 2)
        resp = self.step_post("bot-a", record, 2, cursor="999",
                              pending_choice="all_done",
                              pending_count="0")
        self.assertEqual(resp.status, 302, resp.body[:300])
        events = [e for e in self.read_log()
                  if e.get("kind") == "step_done" and e.get("step") == 2]
        self.assertIn("mới hơn seq trên PC", events[0]["detail"]["note"])
        fresh = self.read_transfer(record["transfer_id"])
        self.assertEqual(fresh["cursor_step2"], 999)

    def test_step2_page_has_required_wording(self):
        record = self.advance_to_step("bot-a", 2)
        resp = self.get("/bots/bot-a/transfer")
        self.assertIn(
            "Kiểm tra số học trên số do chủ nhân nhập".encode(), resp.body)
        self.assertIn("không phải đối chiếu với sổ phía Muse".encode(),
                      resp.body)

    def test_step3_getme_mismatch_blocks(self):
        # §13 #21.
        record = self.advance_to_step("bot-a", 3)
        resp = self.step_post("bot-a", record, 3, bot_code="000000")
        self.assertEqual(resp.status, 200)
        self.assertIn("không khớp".encode(), resp.body)
        self.assertEqual(
            self.read_transfer(record["transfer_id"])["current_step"], 3)

    def test_step3_getme_strips_whitespace(self):
        record = self.advance_to_step("bot-a", 3)
        resp = self.step_post("bot-a", record, 3, bot_code="  123456  ")
        self.assertEqual(resp.status, 302)

    def test_step3_missing_snapshot_passes_with_note(self):
        record = self.advance_to_step("bot-a", 3)
        (self.root / "data" / "bot-a" / "capability.json").unlink()
        resp = self.step_post("bot-a", record, 3, bot_code="123456")
        self.assertEqual(resp.status, 302)
        events = [e for e in self.read_log()
                  if e.get("kind") == "step_done" and e.get("step") == 3]
        self.assertIn("không đối chiếu được getMe (thiếu ảnh chụp)",
                      events[0]["detail"]["note"])

    def test_step3_page_never_shows_expected_id(self):
        record = self.advance_to_step("bot-a", 3)
        resp = self.get("/bots/bot-a/transfer")
        self.assertNotIn(b"123456", resp.body)

    def test_step4_page_has_no_secret_inputs(self):
        record = self.advance_to_step("bot-a", 4)
        resp = self.get("/bots/bot-a/transfer")
        self.assertNotIn(b'type="password"', resp.body)
        self.assertNotIn(b'name="secret', resp.body)
        self.assertNotIn(b'name="token', resp.body)
        self.assertIn("không có ô dán secret".encode(), resp.body)

    def test_step5_cursor_newer_blocked_with_early_fetch_suspicion(self):
        # §13 #17: cursor mới hơn -> chặn + nghi "Y đã lấy sớm".
        record = self.advance_to_step("bot-a", 5)
        fields = {"history_choice": "with_history",
                  "copy_cursor": "yes", "copy_ledger": "yes",
                  "copy_history": "yes", "copy_memory": "yes",
                  "copy_allowlist": "yes", "copy_prompt": "yes",
                  "accounting_choice": "copied", "cursor_step5": "11"}
        resp = self.step_post("bot-a", record, 5, **fields)
        self.assertEqual(resp.status, 200)
        self.assertIn("mới hơn".encode(), resp.body)
        self.assertIn("Y đã lấy sớm".encode(), resp.body)
        self.assertEqual(
            self.read_transfer(record["transfer_id"])["current_step"], 5)

    def test_step5_cursor_older_passes_with_note(self):
        record = self.advance_to_step("bot-a", 5)
        fields = {"history_choice": "with_history",
                  "copy_cursor": "yes", "copy_ledger": "yes",
                  "copy_history": "yes", "copy_memory": "yes",
                  "copy_allowlist": "yes", "copy_prompt": "yes",
                  "accounting_choice": "remeasure_d2", "cursor_step5": "9"}
        resp = self.step_post("bot-a", record, 5, **fields)
        self.assertEqual(resp.status, 302, resp.body[:300])
        events = [e for e in self.read_log()
                  if e.get("kind") == "step_done" and e.get("step") == 5]
        self.assertIn("chống lặp", events[0]["detail"]["note"])

    def test_step5_prompt_card_tick_required(self):
        record = self.advance_to_step("bot-a", 5)
        fields = {"history_choice": "with_history",
                  "copy_cursor": "yes", "copy_ledger": "yes",
                  "copy_history": "yes", "copy_memory": "yes",
                  "copy_allowlist": "yes",
                  "accounting_choice": "copied", "cursor_step5": "10"}
        resp = self.step_post("bot-a", record, 5, **fields)
        self.assertEqual(resp.status, 200)
        self.assertIn("thẻ prompt".encode(), resp.body)

    def test_step5_cross_constraint_blocks_no_history_branch(self):
        # §13 #17: mốc 2 chọn (ii) -> mốc 5 cấm nhánh không-chuyển.
        record = self.advance_to_step("bot-a", 5,
                                      pending_choice="to_new_account")
        fields = {"history_choice": "without_history",
                  "consequence": "yes", "new_prompt": "yes",
                  "cursor_start_choice": "latest"}
        resp = self.step_post("bot-a", record, 5, **fields)
        self.assertEqual(resp.status, 200)
        self.assertIn("không được chọn".encode(), resp.body)

    def test_step5_no_history_branch_requires_ticks(self):
        record = self.advance_to_step("bot-a", 5)
        resp = self.step_post("bot-a", record, 5,
                              history_choice="without_history",
                              consequence="yes",
                              cursor_start_choice="latest")
        self.assertEqual(resp.status, 200)
        self.assertIn("thẻ prompt mới".encode(), resp.body)
        resp = self.step_post("bot-a", record, 5,
                              history_choice="without_history",
                              consequence="yes", new_prompt="yes",
                              cursor_start_choice="zero")
        self.assertEqual(resp.status, 302, resp.body[:300])
        fresh = self.read_transfer(record["transfer_id"])
        self.assertEqual(fresh["history_choice"], "without_history")
        self.assertEqual(fresh["cursor_start_choice"], "zero")


class TestStepSix(WizardFixture):
    def test_step6_writes_label_and_starts_step7(self):
        record = self.advance_to_step("bot-a", 6)
        resp = self.step_post("bot-a", record, 6)
        self.assertEqual(resp.status, 302, resp.body[:300])
        registry = self.read_registry()
        self.assertEqual(
            registry["bots"]["bot-a"]["owner_account"], "tai-khoan-y")
        fresh = self.read_transfer(record["transfer_id"])
        self.assertEqual(fresh["current_step"], 7)
        self.assertTrue(fresh["step7_marker"])
        self.assertEqual(len(fresh["step7_marker"]), 6)
        self.assertIsNotNone(fresh["step7_started_at"])
        self.assertEqual(fresh["step7_fetch_count_at_start"], 5)
        kinds = self.log_kinds()
        self.assertIn("label_changed", kinds)
        self.assertIn("step_done", kinds)

    def test_step6_label_mismatch_blocks_without_overwrite(self):
        # §13 #27: nhãn hiện tại lệch from_label_at_start -> chặn.
        record = self.advance_to_step("bot-a", 6)
        registry = self.read_registry()
        registry["bots"]["bot-a"]["owner_account"] = "tai-khoan-khac"
        self.write_registry(registry["bots"])
        resp = self.step_post("bot-a", record, 6)
        self.assertEqual(resp.status, 200)
        self.assertIn("không khớp".encode(), resp.body)
        self.assertIn("không ghi đè".encode(), resp.body)
        registry = self.read_registry()
        self.assertEqual(registry["bots"]["bot-a"]["owner_account"],
                         "tai-khoan-khac")
        self.assertEqual(
            self.read_transfer(record["transfer_id"])["current_step"], 6)

    def test_step6_crash_reentry_is_idempotent(self):
        # §13 #26: crash giữa mốc 6 — nhãn đã đổi, luồng vẫn ở mốc 6.
        record = self.advance_to_step("bot-a", 6)
        registry = self.read_registry()
        registry["bots"]["bot-a"]["owner_account"] = "tai-khoan-y"
        self.write_registry(registry["bots"])
        resp = self.step_post("bot-a", record, 6)
        self.assertEqual(resp.status, 302, resp.body[:300])
        events = [e for e in self.read_log()
                  if e.get("kind") == "label_changed"]
        self.assertEqual(len(events), 1)
        self.assertIn("label_changed đã xảy ra trước khi crash",
                      events[0]["detail"]["note"])
        fresh = self.read_transfer(record["transfer_id"])
        self.assertEqual(fresh["current_step"], 7)

    def test_step6_corrupt_registry_refused(self):
        # §13 #26: registry hỏng -> không ghi gì, luồng đứng yên.
        # Qua HTTP, route đã từ chối trước (bot không còn trong
        # registry đọc được); tầng store từ chối ghi được kiểm tra
        # trực tiếp ở test_modify_registry_checked_below.
        record = self.advance_to_step("bot-a", 6)
        (self.root / "registry.json").write_text("{ hỏng", encoding="utf-8")
        before = (self.root / "registry.json").read_bytes()
        resp = self.step_post("bot-a", record, 6)
        self.assertEqual(resp.status, 404)
        self.assertEqual((self.root / "registry.json").read_bytes(), before)
        self.assertEqual(
            self.read_transfer(record["transfer_id"])["current_step"], 6)

    def test_modify_registry_checked_rejects_malformed(self):
        (self.root / "registry.json").write_text("{ hỏng", encoding="utf-8")
        with self.assertRaises(ValueError):
            ui_store.modify_registry_checked(
                self.root, lambda data: data["bots"].update({}))
        self.assertEqual(
            (self.root / "registry.json").read_text(encoding="utf-8"),
            "{ hỏng")


class TestStepSevenMatrix(WizardFixture):
    def test_matrix_case_a_passes_sync(self):
        # §13 #18: chỉ thấy nhãn đích -> đạt, tầng sync.
        record = self.advance_to_step("bot-a", 7)
        self.setup_step7_pass("bot-a", record)
        resp = self.step_post("bot-a", record, 7)
        self.assertEqual(resp.status, 302, resp.body[:300])
        fresh = self.read_transfer(record["transfer_id"])
        self.assertEqual(fresh["current_step"], 8)
        self.assertEqual(fresh["step7_reply_tier"], "sync")
        self.assertEqual(fresh["step7_label_tier"], "verified")
        self.assertEqual(fresh["step7_dm_path"], "DM theo raw")
        events = [e for e in self.read_log()
                  if e.get("kind") == "step_done" and e.get("step") == 7]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["detail"]["label_tier"], "verified")

    def test_matrix_case_b_blocked_no_accept_tick(self):
        # §13 #18 + quyết chủ nhân §1.5: không thấy nhãn -> CHẶN,
        # không có đường tick chấp nhận hoàn tất suy giảm.
        record = self.advance_to_step("bot-a", 7)
        now = time.time()
        self.write_fetch_state({"version": 1, "bots": {
            "bot-a": _fetch_entry(now, {}, fetch_count=99)}})
        resp = self.step_post("bot-a", record, 7)
        self.assertEqual(resp.status, 200)
        self.assertIn("Chưa thấy nhãn".encode(), resp.body)
        self.assertNotIn(b"accept_degraded", resp.body)
        self.assertNotIn("chấp nhận hoàn tất khi thiếu nhãn".encode(),
                         resp.body)
        fresh = self.read_transfer(record["transfer_id"])
        self.assertEqual(fresh["current_step"], 7)
        self.assertEqual(fresh["steps"]["7"]["status"], "failed")
        failed = [e for e in self.read_log()
                  if e.get("kind") == "step_failed"]
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0]["detail"]["label_tier"],
                         "degraded-no-label")
        # Tick xác nhận cũng không cứu được khi thiếu nhãn.
        resp = self.step_post("bot-a", fresh, 7, attested="yes")
        self.assertEqual(resp.status, 200)
        self.assertEqual(
            self.read_transfer(record["transfer_id"])["current_step"], 7)

    def test_matrix_case_b_isolated_blocks_despite_other_checks(self):
        # NS1: cô lập case (b) — tin test DM + trả lời đồng bộ + bot
        # đang bật (mọi kiểm tra khác đều đạt), chỉ thiếu nhãn trong
        # fetch-state -> vẫn chặn ở mốc 7, ghi `degraded-no-label`.
        record = self.advance_to_step("bot-a", 7)
        self.setup_step7_pass("bot-a", record)
        now = time.time()
        self.write_fetch_state({"version": 1, "bots": {
            "bot-a": _fetch_entry(now, {}, fetch_count=99)}})
        resp = self.step_post("bot-a", record, 7)
        self.assertEqual(resp.status, 200)
        self.assertIn("Chưa thấy nhãn".encode(), resp.body)
        fresh = self.read_transfer(record["transfer_id"])
        self.assertEqual(fresh["current_step"], 7)
        self.assertEqual(fresh["steps"]["7"]["status"], "failed")
        failed = [e for e in self.read_log()
                  if e.get("kind") == "step_failed"]
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0]["detail"]["label_tier"],
                         "degraded-no-label")
        self.assertEqual(failed[0]["detail"]["case"], "b")

    def test_matrix_case_c_blocked(self):
        record = self.advance_to_step("bot-a", 7)
        now = time.time()
        labels = {"tai-khoan-z": _label_entry(now, [5])}
        self.write_fetch_state({"version": 1, "bots": {
            "bot-a": _fetch_entry(now, labels, fetch_count=99)}})
        resp = self.step_post("bot-a", record, 7)
        self.assertEqual(resp.status, 200)
        self.assertIn("không khớp tài khoản đích".encode(), resp.body)
        self.assertEqual(
            self.read_transfer(record["transfer_id"])["current_step"], 7)

    def test_matrix_case_d_blocked(self):
        record = self.advance_to_step("bot-a", 7)
        now = time.time()
        labels = {"tai-khoan-y": _label_entry(now, [5]),
                  "tai-khoan-x": _label_entry(now, [5])}
        self.write_fetch_state({"version": 1, "bots": {
            "bot-a": _fetch_entry(now, labels, fetch_count=99)}})
        resp = self.step_post("bot-a", record, 7)
        self.assertEqual(resp.status, 200)
        self.assertIn("cả nhãn đích và nhãn khác".encode(), resp.body)
        self.assertEqual(
            self.read_transfer(record["transfer_id"])["current_step"], 7)

    def test_no_fetch_evidence_blocked(self):
        # Chỉ có dấu vết last_seen_at (kiểu 409) mà không tăng
        # fetch_count/last_fetch_at -> chưa đủ bằng chứng lấy tin.
        record = self.advance_to_step("bot-a", 7)
        now = time.time()
        started = ui_store.parse_iso_to_epoch(record["step7_started_at"])
        labels = {"tai-khoan-y": {"first_seen_at": _iso(now - 3600),
                                  "last_seen_at": _iso(now),
                                  "fetch_count": 1,
                                  "recent_seen_at": []}}
        entry = {"fetch_count": 5, "last_fetch_at": _iso(started - 60),
                 "served_seq": 0, "fetch_labels": labels}
        self.write_fetch_state({"version": 1, "bots": {"bot-a": entry}})
        resp = self.step_post("bot-a", record, 7)
        self.assertEqual(resp.status, 200)
        self.assertIn("Chưa thấy lần lấy tin nào".encode(), resp.body)

    def test_old_label_recent_blocks_check2(self):
        # Nhãn cũ còn thấy trong 5 phút (trước lúc bắt đầu mốc 7) ->
        # kiểm tra (2) chặn dù ma trận nhãn đạt.
        record = self.advance_to_step("bot-a", 7)
        now = time.time()
        data = self.read_transfers()
        rec = data["transfers"][record["transfer_id"]]
        rec["step7_started_at"] = _iso(now - 10)
        transfers.write_transfers_data(self.root, data)
        record = self.read_transfer(record["transfer_id"])
        labels = {"tai-khoan-y": _label_entry(now, [5]),
                  "tai-khoan-x": {"first_seen_at": _iso(now - 3600),
                                  "last_seen_at": _iso(now - 30),
                                  "fetch_count": 1,
                                  "recent_seen_at": [_iso(now - 3600)]}}
        self.write_fetch_state({"version": 1, "bots": {
            "bot-a": _fetch_entry(now, labels, fetch_count=99)}})
        self.setup_step7_pass("bot-a", record)
        # setup_step7_pass ghi đè fetch-state; ghi lại nhãn cũ.
        self.write_fetch_state({"version": 1, "bots": {
            "bot-a": _fetch_entry(now, labels, fetch_count=99)}})
        resp = self.step_post("bot-a", record, 7)
        self.assertEqual(resp.status, 200)
        self.assertIn("Tài khoản cũ vẫn đang lấy".encode(), resp.body)
        self.assertEqual(
            self.read_transfer(record["transfer_id"])["current_step"], 7)

    def test_two_reply_groups_need_adjudication(self):
        record = self.advance_to_step("bot-a", 7)
        self.setup_step7_pass("bot-a", record, groups=2)
        resp = self.step_post("bot-a", record, 7)
        self.assertEqual(resp.status, 200)
        self.assertIn("phân xử".encode(), resp.body)
        self.assertEqual(
            self.read_transfer(record["transfer_id"])["current_step"], 7)
        fresh = self.read_transfer(record["transfer_id"])
        resp = self.step_post("bot-a", fresh, 7,
                              adjudication="single_multi_part")
        self.assertEqual(resp.status, 302, resp.body[:300])
        events = [e for e in self.read_log()
                  if e.get("kind") == "step_done" and e.get("step") == 7]
        self.assertEqual(events[0]["detail"]["adjudication"],
                         "single_multi_part")

    def test_two_groups_duplicate_rollback_choice_blocks(self):
        record = self.advance_to_step("bot-a", 7)
        self.setup_step7_pass("bot-a", record, groups=2)
        resp = self.step_post("bot-a", record, 7,
                              adjudication="duplicate_rollback")
        self.assertEqual(resp.status, 200)
        self.assertIn("Quay lại".encode(), resp.body)
        self.assertEqual(
            self.read_transfer(record["transfer_id"])["current_step"], 7)

    def test_same_group_id_counts_as_one_group(self):
        record = self.advance_to_step("bot-a", 7)
        now = time.time()
        marker = record["step7_marker"]
        self.write_fetch_state({"version": 1, "bots": {
            "bot-a": _fetch_entry(
                now, {"tai-khoan-y": _label_entry(now, [5])},
                fetch_count=99)}})
        self.append_queue("bot-a", _queue_row(
            50, now, "mã %s" % marker, event_id="ev-marker",
            raw=_zalo_dm_raw()))
        event_key = "bot-a__ev-marker"
        self.append_reply("bot-a", _reply_row("r1", now, event_key,
                                              group_id="g1"))
        self.append_reply("bot-a", _reply_row("r2", now, event_key,
                                              group_id="g1"))
        resp = self.step_post("bot-a", record, 7)
        self.assertEqual(resp.status, 302, resp.body[:300])

    def test_missing_group_id_counts_separately(self):
        record = self.advance_to_step("bot-a", 7)
        now = time.time()
        marker = record["step7_marker"]
        self.write_fetch_state({"version": 1, "bots": {
            "bot-a": _fetch_entry(
                now, {"tai-khoan-y": _label_entry(now, [5])},
                fetch_count=99)}})
        self.append_queue("bot-a", _queue_row(
            50, now, "mã %s" % marker, event_id="ev-marker",
            raw=_zalo_dm_raw()))
        event_key = "bot-a__ev-marker"
        self.append_reply("bot-a", _reply_row("r1", now, event_key))
        self.append_reply("bot-a", _reply_row("r2", now, event_key))
        resp = self.step_post("bot-a", record, 7)
        self.assertEqual(resp.status, 200)
        self.assertIn("phân xử".encode(), resp.body)

    def test_failed_reply_not_counted(self):
        record = self.advance_to_step("bot-a", 7)
        now = time.time()
        marker = record["step7_marker"]
        self.write_fetch_state({"version": 1, "bots": {
            "bot-a": _fetch_entry(
                now, {"tai-khoan-y": _label_entry(now, [5])},
                fetch_count=99)}})
        self.append_queue("bot-a", _queue_row(
            50, now, "mã %s" % marker, event_id="ev-marker",
            raw=_zalo_dm_raw()))
        event_key = "bot-a__ev-marker"
        self.append_reply("bot-a", _reply_row("r1", now, event_key,
                                              group_id="g1"))
        self.append_reply("bot-a", _reply_row("r2", now, event_key,
                                              status="failed",
                                              group_id="g2"))
        resp = self.step_post("bot-a", record, 7)
        self.assertEqual(resp.status, 302, resp.body[:300])


class TestStepSevenDM(WizardFixture):
    def test_zalo_group_message_blocked(self):
        # §13 #20: tin test không phải DM -> chặn.
        record = self.advance_to_step("bot-a", 7)
        self.setup_step7_pass("bot-a", record, raw=_zalo_group_raw())
        resp = self.step_post("bot-a", record, 7)
        self.assertEqual(resp.status, 200)
        self.assertIn("không phải tin nhắn riêng".encode(), resp.body)

    def test_telegram_dm_passes(self):
        record = self.advance_to_step("bot-b", 7)
        now = time.time()
        marker = record["step7_marker"]
        self.write_fetch_state({"version": 1, "bots": {
            "bot-b": _fetch_entry(
                now, {"tai-khoan-y": _label_entry(now, [5])},
                fetch_count=99)}})
        self.append_queue("bot-b", _queue_row(
            50, now, "mã %s" % marker, event_id="ev-marker",
            raw=_telegram_dm_raw()))
        self.append_reply("bot-b", _reply_row(
            "r1", now, "bot-b__ev-marker", group_id="g1"))
        resp = self.step_post("bot-b", record, 7)
        self.assertEqual(resp.status, 302, resp.body[:300])
        fresh = self.read_transfer(record["transfer_id"])
        self.assertEqual(fresh["step7_dm_path"], "DM theo raw")

    def test_unknown_dm_requires_tick_and_logs_fallback_path(self):
        record = self.advance_to_step("bot-a", 7)
        self.setup_step7_pass("bot-a", record, raw=None)
        resp = self.step_post("bot-a", record, 7)
        self.assertEqual(resp.status, 200)
        self.assertIn("tick xác nhận".encode(), resp.body)
        fresh = self.read_transfer(record["transfer_id"])
        resp = self.step_post("bot-a", fresh, 7, dm_confirm="yes")
        self.assertEqual(resp.status, 302, resp.body[:300])
        events = [e for e in self.read_log()
                  if e.get("kind") == "step_done" and e.get("step") == 7]
        self.assertEqual(events[0]["detail"]["dm_path"],
                         "tin test từ chủ nhân")
        log_text = (self.root / "ui-config"
                    / "transfer_log.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("đã kiểm chứng là DM", log_text)

    def test_wrong_sender_blocked(self):
        record = self.advance_to_step("bot-a", 7)
        now = time.time()
        marker = record["step7_marker"]
        self.write_fetch_state({"version": 1, "bots": {
            "bot-a": _fetch_entry(
                now, {"tai-khoan-y": _label_entry(now, [5])},
                fetch_count=99)}})
        row = _queue_row(50, now, "mã %s" % marker, sender_id="nguoi-la",
                         event_id="ev-marker", raw=_zalo_dm_raw())
        self.append_queue("bot-a", row)
        self.append_reply("bot-a", _reply_row(
            "r1", now, "bot-a__ev-marker", group_id="g1"))
        resp = self.step_post("bot-a", record, 7)
        self.assertEqual(resp.status, 200)
        self.assertIn("không thuộc người chủ".encode(), resp.body)

    def test_missing_allowlist_skips_sender_check(self):
        record = self.advance_to_step("bot-a", 7)
        (self.root / "config" / "bot-a.allowlist.json").unlink()
        self.setup_step7_pass("bot-a", record)
        resp = self.step_post("bot-a", record, 7)
        self.assertEqual(resp.status, 302, resp.body[:300])


class TestStepSevenAttested(WizardFixture):
    def _setup_attested_scene(self, received_ago, started_ago=600):
        record = self.advance_to_step("bot-a", 7)
        now = time.time()
        data = self.read_transfers()
        rec = data["transfers"][record["transfer_id"]]
        rec["step7_started_at"] = _iso(now - started_ago)
        transfers.write_transfers_data(self.root, data)
        record = self.read_transfer(record["transfer_id"])
        labels = {"tai-khoan-y": _label_entry(now, [5])}
        self.write_fetch_state({"version": 1, "bots": {
            "bot-a": _fetch_entry(now, labels, fetch_count=99)}})
        self.append_queue("bot-a", _queue_row(
            50, now - received_ago, "mã %s" % record["step7_marker"],
            event_id="ev-marker", raw=_zalo_dm_raw()))
        return record

    def test_attested_tier_passes_after_five_minutes(self):
        # §13 #16: tầng xác nhận mở sau 5 phút + nhãn verified.
        record = self._setup_attested_scene(received_ago=360)
        resp = self.step_post("bot-a", record, 7, attested="yes")
        self.assertEqual(resp.status, 302, resp.body[:300])
        fresh = self.read_transfer(record["transfer_id"])
        self.assertEqual(fresh["step7_reply_tier"], "attested")
        self.assertEqual(fresh["step7_label_tier"], "verified")

    def test_attested_not_open_before_five_minutes(self):
        record = self._setup_attested_scene(received_ago=60,
                                            started_ago=120)
        resp = self.step_post("bot-a", record, 7, attested="yes")
        self.assertEqual(resp.status, 200)
        self.assertIn("chưa mở".encode(), resp.body)

    def test_attested_blocked_without_verified_label(self):
        record = self._setup_attested_scene(received_ago=360)
        now = time.time()
        self.write_fetch_state({"version": 1, "bots": {
            "bot-a": _fetch_entry(now, {}, fetch_count=99)}})
        resp = self.step_post("bot-a", record, 7, attested="yes")
        self.assertEqual(resp.status, 200)
        self.assertEqual(
            self.read_transfer(record["transfer_id"])["current_step"], 7)


class TestStepSevenTiming(WizardFixture):
    def test_timeout_marks_failed(self):
        # §13 #19: quá 15 phút không đủ bằng chứng -> failed.
        record = self.advance_to_step("bot-a", 7)
        now = time.time()
        data = self.read_transfers()
        rec = data["transfers"][record["transfer_id"]]
        rec["step7_started_at"] = _iso(now - 960)
        transfers.write_transfers_data(self.root, data)
        record = self.read_transfer(record["transfer_id"])
        resp = self.step_post("bot-a", record, 7)
        self.assertEqual(resp.status, 200)
        fresh = self.read_transfer(record["transfer_id"])
        self.assertEqual(fresh["steps"]["7"]["status"], "failed")
        failed = [e for e in self.read_log()
                  if e.get("kind") == "step_failed"]
        self.assertTrue(failed[-1]["detail"]["timed_out"])

    def _setup_window_scene(self, received_ago, started_ago):
        """Cảnh bước 7 có trả lời đồng bộ, tin test nhận cách đây
        ``received_ago`` giây, mốc 7 bắt đầu cách đây ``started_ago``
        giây, nhãn đích đã kiểm chứng."""
        record = self.advance_to_step("bot-a", 7)
        now = time.time()
        data = self.read_transfers()
        rec = data["transfers"][record["transfer_id"]]
        rec["step7_started_at"] = _iso(now - started_ago)
        transfers.write_transfers_data(self.root, data)
        record = self.read_transfer(record["transfer_id"])
        labels = {"tai-khoan-y": _label_entry(now, [5, 30])}
        self.write_fetch_state({"version": 1, "bots": {
            "bot-a": _fetch_entry(now, labels, fetch_count=99)}})
        self.append_queue("bot-a", _queue_row(
            50, now - received_ago, "mã %s" % record["step7_marker"],
            event_id="ev-marker", raw=_zalo_dm_raw()))
        self.append_reply("bot-a", _reply_row(
            "r0", now - received_ago + 60, "bot-a__ev-marker",
            group_id="g1"))
        return record

    def test_reply_window_10min_from_received_at_to_post(self):
        # I2b/N5 (quyết parent 16/11/2026): cửa sổ ghép cặp 10 phút
        # tính từ received_at tới lúc hoàn tất POST — tin 11 phút tuổi
        # dù trả lời đã đồng bộ vẫn bị chặn ở tầng sync; tầng xác nhận
        # (đã mở sau 5 phút + nhãn verified) vẫn qua được.
        record = self._setup_window_scene(received_ago=660,
                                          started_ago=700)
        resp = self.step_post("bot-a", record, 7)
        self.assertEqual(resp.status, 200)
        fresh = self.read_transfer(record["transfer_id"])
        self.assertEqual(fresh["current_step"], 7)
        done7 = [e for e in self.read_log()
                 if e.get("kind") == "step_done" and e.get("step") == 7]
        self.assertEqual(done7, [])
        resp = self.step_post("bot-a", fresh, 7, attested="yes")
        self.assertEqual(resp.status, 302, resp.body[:300])
        fresh = self.read_transfer(record["transfer_id"])
        self.assertEqual(fresh["step7_reply_tier"], "attested")

    def test_reply_window_10min_passes_at_nine_minutes(self):
        record = self._setup_window_scene(received_ago=540,
                                          started_ago=600)
        resp = self.step_post("bot-a", record, 7)
        self.assertEqual(resp.status, 302, resp.body[:300])
        fresh = self.read_transfer(record["transfer_id"])
        self.assertEqual(fresh["step7_reply_tier"], "sync")

    def test_retry_gives_new_marker_unlimited(self):
        record = self.advance_to_step("bot-a", 7)
        first_marker = record["step7_marker"]
        resp = self.post("/bots/bot-a/transfer/retry-step7",
                         {"transfer_id": record["transfer_id"],
                          "revision": str(record["revision"])})
        self.assertEqual(resp.status, 302)
        fresh = self.read_transfer(record["transfer_id"])
        self.assertNotEqual(fresh["step7_marker"], first_marker)
        self.assertEqual(fresh["step7_attempt"], 2)
        self.assertEqual(fresh["steps"]["7"]["status"], "current")
        resp = self.post("/bots/bot-a/transfer/retry-step7",
                         {"transfer_id": fresh["transfer_id"],
                          "revision": str(fresh["revision"])})
        self.assertEqual(resp.status, 302)
        self.assertEqual(
            self.read_transfer(record["transfer_id"])["step7_attempt"], 3)

    def test_retry_does_not_refresh_expiry(self):
        record = self.advance_to_step("bot-a", 7)
        before = record["expires_at"]
        resp = self.post("/bots/bot-a/transfer/retry-step7",
                         {"transfer_id": record["transfer_id"],
                          "revision": str(record["revision"])})
        self.assertEqual(resp.status, 302)
        self.assertEqual(
            self.read_transfer(record["transfer_id"])["expires_at"], before)

    def test_restart_keeps_step7_marker(self):
        # §13 #24: restart giữa mốc 7 giữ nguyên mã + mốc.
        record = self.advance_to_step("bot-a", 7)
        marker = record["step7_marker"]
        started = record["step7_started_at"]
        app2 = ui_app.UiApp(
            self.root, unit_runner=self._fake_runner,
            unit_status_fn=lambda bot_id: "active",
            tailscale_fn=lambda: {"up": True, "ip": "100.64.0.5"},
            log_fn=lambda bot_id, limit=50: [],
            verify_fn=lambda p, u, t: (True, {"id": "999"}),
            gateway_status_fn=lambda: "active")
        self.assertIsNotNone(app2)
        fresh = self.read_transfer(record["transfer_id"])
        self.assertEqual(fresh["step7_marker"], marker)
        self.assertEqual(fresh["step7_started_at"], started)


class TestStepsEightNine(WizardFixture):
    def _reach_step8(self):
        record = self.advance_to_step("bot-a", 7)
        self.setup_step7_pass("bot-a", record)
        resp = self.step_post("bot-a", record, 7)
        self.assertEqual(resp.status, 302, resp.body[:300])
        return self.read_transfer(record["transfer_id"])

    def test_step8_vault_tick_required(self):
        record = self._reach_step8()
        resp = self.step_post("bot-a", record, 8,
                              cleanup_fetcher="yes",
                              cleanup_syncer="yes",
                              history_keep_decision="kept_at_X")
        self.assertEqual(resp.status, 200)
        self.assertIn("gỡ credential".encode(), resp.body)

    def test_step8_history_decision_required(self):
        record = self._reach_step8()
        resp = self.step_post("bot-a", record, 8,
                              cleanup_fetcher="yes",
                              cleanup_syncer="yes",
                              cleanup_vault="yes")
        self.assertEqual(resp.status, 200)
        self.assertIn("Nơi giữ lịch sử".encode(), resp.body)

    def test_step8_page_warns_vault_unverifiable(self):
        self._reach_step8()
        resp = self.get("/bots/bot-a/transfer")
        self.assertIn("không có cơ chế kiểm chứng".encode(), resp.body)

    def test_step8_page_says_suppression_ends(self):
        # N7: form mốc 8 nói rõ chế độ tạm ẩn cảnh báo trùng lấy kết
        # thúc sau mốc 8.
        self._reach_step8()
        resp = self.get("/bots/bot-a/transfer")
        self.assertIn("chế độ tạm ẩn cảnh báo trùng lấy kết thúc".encode(),
                      resp.body)

    def test_step9_summary_shows_both_tiers(self):
        record = self._reach_step8()
        resp = self.step_post("bot-a", record, 8,
                              cleanup_fetcher="yes",
                              cleanup_syncer="yes",
                              cleanup_vault="yes",
                              history_keep_decision="kept_at_X")
        self.assertEqual(resp.status, 302)
        resp = self.get("/bots/bot-a/transfer")
        self.assertIn("đi đủ tuyến".encode(), resp.body)
        self.assertIn("Nhãn đích đã được kiểm chứng".encode(), resp.body)

    def test_full_happy_path_completes(self):
        # §13 #14: toàn bộ 10 mốc -> completed + nhãn đích + xóa luồng.
        record = self._reach_step8()
        resp = self.step_post("bot-a", record, 8,
                              cleanup_fetcher="yes",
                              cleanup_syncer="yes",
                              cleanup_vault="yes",
                              history_keep_decision="archived_at")
        self.assertEqual(resp.status, 302)
        record = self.read_transfer(record["transfer_id"])
        resp = self.step_post("bot-a", record, 9)
        self.assertEqual(resp.status, 200)
        self.assertIn("Đã hoàn tất chuyển bot".encode(), resp.body)
        self.assertIsNone(self.read_transfer(record["transfer_id"]))
        registry = self.read_registry()
        self.assertEqual(registry["bots"]["bot-a"]["owner_account"],
                         "tai-khoan-y")
        completed = [e for e in self.read_log()
                     if e.get("kind") == "completed"]
        self.assertEqual(len(completed), 1)
        self.assertEqual(completed[0]["detail"]["actor"], "ui-owner")
        # N4: `completed` mang đủ tóm tắt để đối chiếu sau này.
        detail = completed[0]["detail"]
        self.assertEqual(detail["history_choice"], "with_history")
        self.assertEqual(detail["cursor_step2"], 10)
        self.assertEqual(detail["cursor_step5"], 10)
        self.assertEqual(detail["label_tier"], "verified")
        self.assertEqual(detail["reply_tier"], "sync")
        done_steps = sorted(e.get("step") for e in self.read_log()
                            if e.get("kind") == "step_done")
        self.assertEqual(done_steps, [0, 1, 2, 3, 4, 5, 6, 7, 8])

    def test_complete_twice_no_duplicate(self):
        # §13 #34: bấm hoàn tất lại không ghi trùng completed.
        record = self._reach_step8()
        self.step_post("bot-a", record, 8,
                       cleanup_fetcher="yes", cleanup_syncer="yes",
                       cleanup_vault="yes",
                       history_keep_decision="kept_at_X")
        record = self.read_transfer(record["transfer_id"])
        self.step_post("bot-a", record, 9)
        resp = self.step_post("bot-a", record, 9)
        self.assertEqual(resp.status, 200)
        self.assertIn("không còn".encode(), resp.body)
        completed = [e for e in self.read_log()
                     if e.get("kind") == "completed"]
        self.assertEqual(len(completed), 1)


class TestRollbackCancel(WizardFixture):
    def _rollback_form(self, record, **overrides):
        form = {"transfer_id": record["transfer_id"],
                "revision": str(record["revision"]),
                "stop_fetcher_y": "yes", "no_pending_y": "yes",
                "reenable_x": "yes", "vault_decision": "kept",
                "reason_choice": "Đổi ý — chưa chuyển nữa",
                "reason_note": ""}
        form.update(overrides)
        return form

    def test_rollback_restores_label_after_step6(self):
        # §13 #22.
        record = self.advance_to_step("bot-a", 7)
        # N8: trang rollback nhắc bản sao lịch sử tại Y vẫn còn.
        resp = self.get("/bots/bot-a/transfer/rollback")
        self.assertIn("Bản sao lịch sử tại tài khoản mới vẫn còn".encode(),
                      resp.body)
        self.assertIn("Không ghi secret vào lý do".encode(), resp.body)
        resp = self.post("/bots/bot-a/transfer/rollback",
                         self._rollback_form(record))
        self.assertEqual(resp.status, 302)
        registry = self.read_registry()
        self.assertEqual(registry["bots"]["bot-a"]["owner_account"],
                         "tai-khoan-x")
        self.assertIsNone(self.read_transfer(record["transfer_id"]))
        rolled = [e for e in self.read_log()
                  if e.get("kind") == "rolled_back"]
        self.assertEqual(len(rolled), 1)
        self.assertEqual(rolled[0]["detail"]["reason"],
                         "Đổi ý — chưa chuyển nữa")
        self.assertTrue(rolled[0]["detail"]["cleanup_owed"])
        # N8: ghi chú gộp cả nợ dọn secret lẫn bản sao lịch sử tại Y.
        self.assertIn("Y vẫn giữ secret — nợ dọn",
                      rolled[0]["detail"]["note"])
        self.assertIn("Bản sao lịch sử tại Y vẫn còn",
                      rolled[0]["detail"]["note"])

    def test_rollback_without_history_has_no_history_note(self):
        # N8: bước 5 chọn không chuyển lịch sử thì nhật ký không ghi
        # câu bản sao lịch sử, trang rollback cũng không nhắc.
        record = self.advance_to_step("bot-a", 5)
        resp = self.step_post("bot-a", record, 5,
                              history_choice="without_history",
                              consequence="yes", new_prompt="yes",
                              cursor_start_choice="latest")
        self.assertEqual(resp.status, 302, resp.body[:300])
        record = self.read_transfer(record["transfer_id"])
        resp = self.step_post("bot-a", record, 6)
        self.assertEqual(resp.status, 302, resp.body[:300])
        record = self.read_transfer(record["transfer_id"])
        resp = self.get("/bots/bot-a/transfer/rollback")
        self.assertNotIn("Bản sao lịch sử tại tài khoản mới".encode(),
                         resp.body)
        resp = self.post("/bots/bot-a/transfer/rollback",
                         self._rollback_form(record))
        self.assertEqual(resp.status, 302)
        rolled = [e for e in self.read_log()
                  if e.get("kind") == "rolled_back"]
        self.assertEqual(len(rolled), 1)
        self.assertEqual(rolled[0]["detail"]["note"],
                         "Y vẫn giữ secret — nợ dọn")

    def test_rollback_with_mismatched_label_refuses_and_keeps_flow(self):
        # NS2: qua mốc 6, nhãn chủ quản bị đổi thành giá trị thứ ba
        # (không phải from/to) -> rollback báo lỗi, nhãn không đổi,
        # luồng còn nguyên, không ghi sự kiện rolled_back.
        record = self.advance_to_step("bot-a", 7)
        registry = self.read_registry()
        registry["bots"]["bot-a"]["owner_account"] = "tai-khoan-z"
        self.write_registry(registry["bots"])
        resp = self.post("/bots/bot-a/transfer/rollback",
                         self._rollback_form(record))
        self.assertEqual(resp.status, 200)
        self.assertIn("không khớp tài khoản đích".encode(), resp.body)
        self.assertEqual(
            self.read_registry()["bots"]["bot-a"]["owner_account"],
            "tai-khoan-z")
        fresh = self.read_transfer(record["transfer_id"])
        self.assertIsNotNone(fresh)
        self.assertEqual(fresh["current_step"], 7)
        rolled = [e for e in self.read_log()
                  if e.get("kind") == "rolled_back"]
        self.assertEqual(rolled, [])

    def test_rollback_before_step6_keeps_label(self):
        record = self.advance_to_step("bot-a", 3)
        resp = self.post("/bots/bot-a/transfer/rollback",
                         self._rollback_form(record, vault_decision="removed"))
        self.assertEqual(resp.status, 302)
        registry = self.read_registry()
        self.assertEqual(registry["bots"]["bot-a"]["owner_account"],
                         "tai-khoan-x")
        rolled = [e for e in self.read_log()
                  if e.get("kind") == "rolled_back"]
        self.assertFalse(rolled[0]["detail"]["cleanup_owed"])

    def test_rollback_blocked_after_step8(self):
        record = self.advance_to_step("bot-a", 7)
        self.setup_step7_pass("bot-a", record)
        self.step_post("bot-a", record, 7)
        record = self.read_transfer(record["transfer_id"])
        self.step_post("bot-a", record, 8,
                       cleanup_fetcher="yes", cleanup_syncer="yes",
                       cleanup_vault="yes",
                       history_keep_decision="kept_at_X")
        resp = self.get("/bots/bot-a/transfer/rollback")
        self.assertIn("đã đóng".encode(), resp.body)
        record = self.read_transfer(record["transfer_id"])
        resp = self.post("/bots/bot-a/transfer/rollback",
                         self._rollback_form(record))
        self.assertEqual(resp.status, 200)
        self.assertIn("đã đóng".encode(), resp.body)

    def test_rollback_reason_too_long_rejected(self):
        record = self.advance_to_step("bot-a", 3)
        resp = self.post("/bots/bot-a/transfer/rollback",
                         self._rollback_form(
                             record, reason_note="x" * 250))
        self.assertEqual(resp.status, 200)
        self.assertIn("tối đa 200 ký tự".encode(), resp.body)
        self.assertIsNotNone(self.read_transfer(record["transfer_id"]))

    def test_rollback_requires_checklist(self):
        record = self.advance_to_step("bot-a", 3)
        form = self._rollback_form(record)
        del form["reenable_x"]
        resp = self.post("/bots/bot-a/transfer/rollback", form)
        self.assertEqual(resp.status, 200)
        self.assertIn("checklist".encode(), resp.body)
        self.assertIsNotNone(self.read_transfer(record["transfer_id"]))

    def _cancel_flow(self, record, reason_note=""):
        resp = self.post("/bots/bot-a/transfer/cancel",
                         {"transfer_id": record["transfer_id"],
                          "revision": str(record["revision"]),
                          "reason_choice": "Đổi ý — chưa chuyển nữa",
                          "reason_note": reason_note})
        self.assertEqual(resp.status, 200)
        token = re.search(
            rb'name="confirm_token" value="([^"]+)"',
            resp.body).group(1).decode()
        return self.post("/bots/bot-a/transfer/cancel/execute",
                         {"confirm_token": token})

    def test_cancel_after_step6_two_step_and_reminder(self):
        # §13 #23: hủy sau mốc 6 -> nhãn giữ nguyên + dòng nhắc bền.
        record = self.advance_to_step("bot-a", 7)
        resp = self.get("/bots/bot-a/transfer/cancel")
        self.assertIn("GIỮ NGUYÊN".encode(), resp.body)
        self.assertIn("Mốc 8 CHƯA làm".encode(), resp.body)
        resp = self._cancel_flow(record)
        self.assertEqual(resp.status, 302)
        self.assertIsNone(self.read_transfer(record["transfer_id"]))
        registry = self.read_registry()
        self.assertEqual(registry["bots"]["bot-a"]["owner_account"],
                         "tai-khoan-y")
        cancelled = [e for e in self.read_log()
                     if e.get("kind") == "cancelled"]
        self.assertEqual(len(cancelled), 1)
        self.assertTrue(cancelled[0]["detail"]["cleanup_owed"])
        resp = self.get("/bots/bot-a")
        self.assertIn("Dọn dẹp tay".encode(), resp.body)
        resp = self.post("/bots/bot-a/transfer/dismiss-reminder", {})
        self.assertEqual(resp.status, 302)
        confirmed = [e for e in self.read_log()
                     if e.get("kind") == "cleanup_confirmed"]
        self.assertEqual(len(confirmed), 1)
        resp = self.get("/bots/bot-a")
        self.assertNotIn("Dọn dẹp tay".encode(), resp.body)

    def test_cancel_before_step6_no_cleanup_owed(self):
        record = self.advance_to_step("bot-a", 2)
        resp = self._cancel_flow(record)
        self.assertEqual(resp.status, 302)
        cancelled = [e for e in self.read_log()
                     if e.get("kind") == "cancelled"]
        self.assertFalse(cancelled[0]["detail"]["cleanup_owed"])
        resp = self.get("/bots/bot-a")
        self.assertNotIn("Dọn dẹp tay".encode(), resp.body)

    def test_cancel_execute_bad_token_rejected(self):
        record = self.advance_to_step("bot-a", 2)
        resp = self.post("/bots/bot-a/transfer/cancel/execute",
                         {"confirm_token": "token-sai"})
        self.assertEqual(resp.status, 403)
        self.assertIsNotNone(self.read_transfer(record["transfer_id"]))

    def test_cancel_form_has_no_secret_wording(self):
        # N7: form hủy nhắc không ghi secret vào lý do.
        self.advance_to_step("bot-a", 2)
        resp = self.get("/bots/bot-a/transfer/cancel")
        self.assertIn("Không ghi secret vào lý do".encode(), resp.body)

    def test_dismiss_without_reminder_appends_nothing(self):
        # N11b: không có nhắc dở thật (hủy trước mốc 6, cleanup_owed
        # sai) thì dismiss chỉ chuyển hướng, không ghi cleanup_confirmed.
        record = self.advance_to_step("bot-a", 2)
        resp = self._cancel_flow(record)
        self.assertEqual(resp.status, 302)
        resp = self.post("/bots/bot-a/transfer/dismiss-reminder", {})
        self.assertEqual(resp.status, 302)
        confirmed = [e for e in self.read_log()
                     if e.get("kind") == "cleanup_confirmed"]
        self.assertEqual(confirmed, [])


class TestOperationLocks(WizardFixture):
    def test_delete_confirm_before_transfer_execute_blocked(self):
        # §13 #25: confirm phát hành trước khi luồng bắt đầu, thực thi
        # sau -> vẫn bị chặn (kiểm tra lại trong khóa).
        resp = self.post("/bots/bot-a/delete", {})
        self.assertEqual(resp.status, 200)
        token = re.search(rb'name="confirm_token" value="([^"]+)"',
                          resp.body).group(1).decode()
        self.start_transfer()
        resp = self.post("/bots/bot-a/delete/execute",
                         {"confirm_token": token})
        self.assertEqual(resp.status, 200)
        self.assertIn("bị khóa".encode(), resp.body)
        self.assertIn("bot-a", self.read_registry()["bots"])

    def test_delete_confirm_blocked_during_transfer(self):
        self.start_transfer()
        resp = self.post("/bots/bot-a/delete", {})
        self.assertIn("bị khóa".encode(), resp.body)

    def test_replace_token_blocked_during_transfer(self):
        self.start_transfer()
        resp = self.get("/bots/bot-a/replace-token")
        self.assertIn("bị khóa".encode(), resp.body)
        (self.root / "secrets" / "bot-a.token").write_text("OLDTOKEN")
        resp = self.post("/bots/bot-a/replace-token",
                         {"token1": "NEWTOKEN", "token2": "NEWTOKEN",
                          "confirm": "yes"})
        self.assertIn("bị khóa".encode(), resp.body)
        self.assertEqual(
            (self.root / "secrets" / "bot-a.token").read_text(), "OLDTOKEN")

    def test_confirm_vault_blocked_during_transfer(self):
        registry = self.read_registry()
        registry["bots"]["bot-a"]["token_pending_verification"] = True
        self.write_registry(registry["bots"])
        self.start_transfer()
        resp = self.post("/bots/bot-a/confirm-vault", {})
        self.assertIn("bị khóa".encode(), resp.body)
        self.assertTrue(self.read_registry()["bots"]["bot-a"][
            "token_pending_verification"])

    def test_edit_owner_change_rejected_during_transfer(self):
        self.start_transfer()
        resp = self.post("/bots/bot-a/edit",
                         {"display_name": "Bot A", "platform": "zalo",
                          "bot_kind": "one_to_one",
                          "owner_account": "tai-khoan-y",
                          "allowed_chats": "o1",
                          "owner_sender_ids": "o1",
                          "default_sender_policy": "deny",
                          "group_privacy": "on"})
        self.assertEqual(resp.status, 200)
        self.assertIn("đang chuyển".encode(), resp.body)
        self.assertEqual(self.read_registry()["bots"]["bot-a"][
            "owner_account"], "tai-khoan-x")

    def test_control_not_locked_during_transfer(self):
        self.start_transfer()
        resp = self.post("/bots/bot-a/control", {"action": "restart"})
        self.assertEqual(resp.status, 200)
        self.assertNotIn("bị khóa".encode(), resp.body)
        self.assertIn(b"confirm_token", resp.body)

    def test_account_delete_blocked_for_transfer_parties(self):
        self.start_transfer()
        resp = self.post("/accounts/tai-khoan-y/delete", {})
        self.assertIn("Chưa gỡ được tài khoản".encode(), resp.body)
        resp = self.post("/accounts/tai-khoan-x/delete", {})
        self.assertIn("Chưa gỡ được tài khoản".encode(), resp.body)


class TestExpiry(WizardFixture):
    def test_expired_transfer_post_writes_expired(self):
        # §13 #24: hết hạn 72h -> ghi expired + xóa ở POST đầu tiên.
        record = self.advance_to_step("bot-a", 7)
        now = time.time()
        data = self.read_transfers()
        rec = data["transfers"][record["transfer_id"]]
        rec["last_progress_at"] = _iso(now - 73 * 3600)
        rec["expires_at"] = _iso(now - 3600)
        transfers.write_transfers_data(self.root, data)
        record = self.read_transfer(record["transfer_id"])
        resp = self.step_post("bot-a", record, 7)
        self.assertEqual(resp.status, 200)
        self.assertIn("hết hạn".encode(), resp.body)
        self.assertIsNone(self.read_transfer(record["transfer_id"]))
        expired = [e for e in self.read_log()
                   if e.get("kind") == "expired"]
        self.assertEqual(len(expired), 1)
        self.assertTrue(expired[0]["detail"]["cleanup_owed"])

    def test_startup_sweep_expires_stale_transfer(self):
        now = time.time()
        record = transfers.new_transfer_record(
            "bot-a", "tai-khoan-x", "tai-khoan-x", "tai-khoan-y",
            now - 80 * 3600)
        record["last_progress_at"] = _iso(now - 80 * 3600)
        record["expires_at"] = _iso(now - 8 * 3600)
        transfers.write_transfers_data(
            self.root, {"version": 1,
                        "transfers": {record["transfer_id"]: record}})
        app2 = ui_app.UiApp(
            self.root, unit_runner=self._fake_runner,
            unit_status_fn=lambda bot_id: "active",
            tailscale_fn=lambda: {"up": True, "ip": "100.64.0.5"},
            log_fn=lambda bot_id, limit=50: [],
            verify_fn=lambda p, u, t: (True, {"id": "999"}),
            gateway_status_fn=lambda: "active")
        self.assertIsNotNone(app2)
        self.assertIsNone(self.read_transfer(record["transfer_id"]))
        expired = [e for e in self.read_log()
                   if e.get("kind") == "expired"]
        self.assertEqual(len(expired), 1)
        self.assertFalse(expired[0]["detail"]["cleanup_owed"])

    def test_completing_step_refreshes_expiry(self):
        record = self.start_transfer()
        before = record["expires_at"]
        time.sleep(0.01)
        self.advance_to_step("bot-a", 2, record=record)
        after = self.read_transfer(record["transfer_id"])["expires_at"]
        self.assertGreater(after, before)


class TestMarkerUnits(WizardFixture):
    def test_find_marker_only_searches_text_field(self):
        # §13 #32: mã trong caption/file_hint không tính.
        now = time.time()
        row = _queue_row(1, now, "tin thường", event_id="ev1")
        row["record"]["caption"] = "mã ABCDEF"
        row["record"]["file_hint"] = "ABCDEF.pdf"
        self.write_queue("bot-a", [row])
        found = transfers.find_marker_message(
            self.root, "bot-a", "ABCDEF", now - 60)
        self.assertIsNone(found)

    def test_find_marker_first_match_wins(self):
        now = time.time()
        self.write_queue("bot-a", [
            _queue_row(1, now, "mã ABCDEF đầu", event_id="ev-first"),
            _queue_row(2, now + 1, "mã ABCDEF sau", event_id="ev-second"),
        ])
        found = transfers.find_marker_message(
            self.root, "bot-a", "ABCDEF", now - 60)
        self.assertEqual(found["event_key"], "bot-a__ev-first")

    def test_find_marker_ignores_before_start(self):
        now = time.time()
        self.write_queue("bot-a", [
            _queue_row(1, now - 120, "mã ABCDEF cũ", event_id="ev-old"),
        ])
        found = transfers.find_marker_message(
            self.root, "bot-a", "ABCDEF", now - 60)
        self.assertIsNone(found)

    def test_generate_marker_charset_and_uniqueness(self):
        now = time.time()
        self.write_queue("bot-a", [
            _queue_row(1, now - 100, "tin thường 1"),
            _queue_row(2, now - 200, "tin thường 2"),
        ])
        marker = transfers.generate_step7_marker(self.root, "bot-a", now)
        self.assertEqual(len(marker), 6)
        for char in marker:
            self.assertIn(char, transfers.MARKER_ALPHABET)
        self.assertNotIn("0", transfers.MARKER_ALPHABET)
        self.assertNotIn("O", transfers.MARKER_ALPHABET)
        self.assertNotIn("1", transfers.MARKER_ALPHABET)
        self.assertNotIn("l", transfers.MARKER_ALPHABET)

    def test_generate_marker_avoids_recent_texts(self):
        marker = transfers.generate_marker(["XYZABC", "hello XYZABC"])
        self.assertNotEqual(marker, "XYZABC")

    def test_dm_check_variants(self):
        self.assertEqual(transfers.dm_check(
            {"raw": _zalo_dm_raw()}, "zalo"), "dm")
        self.assertEqual(transfers.dm_check(
            {"raw": _zalo_group_raw()}, "zalo"), "not_dm")
        self.assertEqual(transfers.dm_check(
            {"raw": _telegram_dm_raw()}, "telegram"), "dm")
        self.assertEqual(transfers.dm_check(
            {"raw": {"message": {"chat": {"type": "group"}}}},
            "telegram"), "not_dm")
        self.assertEqual(transfers.dm_check({"raw": {}}, "zalo"), "unknown")
        self.assertEqual(transfers.dm_check({}, "zalo"), "unknown")
        self.assertEqual(transfers.dm_check(
            {"raw": {"message": {"chat": {"chat_type": "PRIVATE"}}}},
            "zalo"), "unknown")

    def test_reply_groups_contract(self):
        now = time.time()
        self.write_replies("bot-a", [
            _reply_row("r1", now, "bot-a__ev1", group_id="g1"),
            _reply_row("r2", now, "bot-a__ev1", group_id="g1"),
            _reply_row("r3", now, "bot-a__ev1", group_id="g2"),
            _reply_row("r4", now, "bot-a__ev1"),
            _reply_row("r5", now, "bot-a__ev1", status="failed",
                       group_id="g3"),
            _reply_row("r6", now, "bot-a__evX", group_id="g1"),
        ])
        groups, total = transfers.reply_groups(
            self.root, "bot-a", "bot-a__ev1")
        self.assertEqual(groups, 3)  # g1, g2, 1 mục thiếu group_id
        self.assertEqual(total, 4)


class TestLogFailure(WizardFixture):
    def test_log_write_failure_blocks_step(self):
        # §13 #34: lỗi ghi nhật ký raise + chặn thao tác (B4).
        record = self.start_transfer()
        now = time.time()
        self.write_fetch_state({"version": 1, "bots": {
            "bot-a": _fetch_entry(now - 300, {}, fetch_count=5)}})
        log_path = self.root / "ui-config" / "transfer_log.jsonl"
        log_path.unlink()
        log_path.mkdir()
        self.addCleanup(lambda: log_path.rmdir())
        resp = self.step_post("bot-a", record, 1, confirm="yes")
        self.assertEqual(resp.status, 200)
        self.assertIn("Không ghi được nhật ký".encode(), resp.body)
        fresh = self.read_transfer(record["transfer_id"])
        self.assertEqual(fresh["current_step"], 1)
        self.assertEqual(fresh["revision"], record["revision"])

    def test_log_failure_raises_in_helper(self):
        log_path = self.root / "ui-config" / "transfer_log.jsonl"
        log_path.mkdir()
        self.addCleanup(lambda: log_path.rmdir())
        with self.assertRaises(OSError):
            transfers.append_transfer_event(
                self.root, {"ts": 1, "kind": "step_done"})


class TestStepSevenPausedDisabled(WizardFixture):
    def test_paused_bot_blocks_step7(self):
        record = self.advance_to_step("bot-a", 7)
        self.setup_step7_pass("bot-a", record)
        registry = self.read_registry()
        registry["bots"]["bot-a"]["paused"] = True
        self.write_registry(registry["bots"])
        resp = self.step_post("bot-a", record, 7)
        self.assertEqual(resp.status, 200)
        self.assertIn("tạm dừng".encode(), resp.body)
        self.assertEqual(
            self.read_transfer(record["transfer_id"])["current_step"], 7)

    def test_disabled_bot_blocks_step7(self):
        record = self.advance_to_step("bot-a", 7)
        self.setup_step7_pass("bot-a", record)
        registry = self.read_registry()
        registry["bots"]["bot-a"]["enabled"] = False
        self.write_registry(registry["bots"])
        resp = self.step_post("bot-a", record, 7)
        self.assertEqual(resp.status, 200)
        self.assertIn("đang tắt".encode(), resp.body)


class TestWizardEntryPoint(WizardFixture):
    def test_detail_page_links_to_wizard(self):
        resp = self.get("/bots/bot-a")
        self.assertIn(b"/bots/bot-a/transfer", resp.body)
        self.assertIn("Chuyển bot".encode(), resp.body)

    def test_detail_page_shows_continue_during_transfer(self):
        self.start_transfer()
        resp = self.get("/bots/bot-a")
        self.assertIn("Tiếp tục chuyển".encode(), resp.body)
        self.assertIn("Đang chuyển".encode(), resp.body)


class TestRetryAfterFailed(WizardFixture):
    def test_retry_after_timeout_failed_resets_current(self):
        record = self.advance_to_step("bot-a", 7)
        now = time.time()
        data = self.read_transfers()
        rec = data["transfers"][record["transfer_id"]]
        rec["step7_started_at"] = _iso(now - 960)
        transfers.write_transfers_data(self.root, data)
        record = self.read_transfer(record["transfer_id"])
        self.step_post("bot-a", record, 7)
        failed = self.read_transfer(record["transfer_id"])
        self.assertEqual(failed["steps"]["7"]["status"], "failed")
        resp = self.post("/bots/bot-a/transfer/retry-step7",
                         {"transfer_id": failed["transfer_id"],
                          "revision": str(failed["revision"])})
        self.assertEqual(resp.status, 302)
        fresh = self.read_transfer(record["transfer_id"])
        self.assertEqual(fresh["steps"]["7"]["status"], "current")
        self.assertEqual(fresh["step7_attempt"], 2)


class TestCancelAtStepNine(WizardFixture):
    def test_cancel_at_step9_no_cleanup_owed(self):
        record = self.advance_to_step("bot-a", 7)
        self.setup_step7_pass("bot-a", record)
        self.step_post("bot-a", record, 7)
        record = self.read_transfer(record["transfer_id"])
        self.step_post("bot-a", record, 8,
                       cleanup_fetcher="yes", cleanup_syncer="yes",
                       cleanup_vault="yes",
                       history_keep_decision="kept_at_X")
        record = self.read_transfer(record["transfer_id"])
        resp = self.get("/bots/bot-a/transfer/cancel")
        self.assertIn("GIỮ NGUYÊN".encode(), resp.body)
        self.assertNotIn("Mốc 8 CHƯA làm".encode(), resp.body)
        resp = self.post("/bots/bot-a/transfer/cancel",
                         {"transfer_id": record["transfer_id"],
                          "revision": str(record["revision"]),
                          "reason_choice": "Đổi ý — chưa chuyển nữa",
                          "reason_note": ""})
        token = re.search(rb'name="confirm_token" value="([^"]+)"',
                          resp.body).group(1).decode()
        resp = self.post("/bots/bot-a/transfer/cancel/execute",
                         {"confirm_token": token})
        self.assertEqual(resp.status, 302)
        cancelled = [e for e in self.read_log()
                     if e.get("kind") == "cancelled"]
        self.assertFalse(cancelled[0]["detail"]["cleanup_owed"])


class TestStepConfirmTicks(WizardFixture):
    def test_step1_requires_confirm_tick(self):
        record = self.start_transfer()
        now = time.time()
        self.write_fetch_state({"version": 1, "bots": {
            "bot-a": _fetch_entry(now - 300, {}, fetch_count=5)}})
        resp = self.step_post("bot-a", record, 1)
        self.assertEqual(resp.status, 200)
        self.assertIn("Tick xác nhận".encode(), resp.body)

    def test_step4_requires_confirm_tick(self):
        record = self.advance_to_step("bot-a", 4)
        resp = self.step_post("bot-a", record, 4)
        self.assertEqual(resp.status, 200)
        self.assertIn("Tick xác nhận".encode(), resp.body)


if __name__ == "__main__":
    unittest.main()
