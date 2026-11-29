#!/usr/bin/env python3
"""Test tầng dữ liệu UI (pc/ui/ui_store.py): trạng thái GĐ3a/GĐ3b,
hợp nhất lịch sử, cảnh báo, redact. unittest, stdlib-only."""

import json
import os
import stat
import tempfile
import time
import unittest
from pathlib import Path

from pc.ui import ui_store
from pc.ui.ui_store import (
    ACTIVITY_LIMIT,
    CHIP_NO_REPLY_SEEN,
    G3A_NOTICE,
    STATUS_FETCHED,
    STATUS_NEW,
)

NOW = 1793000000.0


def _iso(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(epoch))


def _queue_row(seq, epoch, chat_id="chat1", text="xin chào",
               sender="Bạn A", event_id=None, title="Nhóm 1"):
    return {
        "seq": seq,
        "received_at": _iso(epoch),
        "event_id": event_id or ("ev%d" % seq),
        "record": {
            "chat_id": chat_id,
            "chat_title": title,
            "sender_id": "s1",
            "sender_name": sender,
            "text": text,
            "event_id": event_id or ("ev%d" % seq),
            "received_at": _iso(epoch),
        },
    }


def _reply_row(reply_key, epoch, chat_id="chat1", event_key="bot-a__ev1",
               status="sent", text="trả lời đây"):
    return {
        "reply_key": reply_key,
        "bot_id": "bot-a",
        "chat_id": chat_id,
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


class StoreFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "config").mkdir()
        (self.root / "data" / "bot-a").mkdir(parents=True)
        (self.root / "ui-config").mkdir()

    def write_registry(self, bots):
        (self.root / "registry.json").write_text(
            json.dumps({"version": 1, "bots": bots}), encoding="utf-8")

    def write_state(self, bot_id, **overrides):
        state = {
            "token_state": "ok",
            "last_poll_ok": True,
            "last_poll_at": _iso(NOW - 30),
            "updated_at": _iso(NOW - 30),
            "queue_latest_seq": 2,
            "consec_err": 0,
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


class TestTextHelpers(unittest.TestCase):
    def test_preview_short_unchanged(self):
        self.assertEqual(ui_store.preview_text("abc"), "abc")

    def test_preview_exact_40_unchanged(self):
        text = "a" * 40
        self.assertEqual(ui_store.preview_text(text), text)

    def test_preview_cuts_at_char_boundary_with_ellipsis(self):
        text = "a" * 41
        self.assertEqual(ui_store.preview_text(text), "a" * 40 + "…")

    def test_preview_unicode_counts_code_points(self):
        text = "é" * 41
        self.assertEqual(ui_store.preview_text(text), "é" * 40 + "…")

    def test_preview_single_emoji_not_split(self):
        text = "😀" * 41
        out = ui_store.preview_text(text)
        self.assertEqual(out, "😀" * 40 + "…")

    def test_preview_newlines_become_spaces(self):
        self.assertEqual(ui_store.preview_text("a\nb\nc"), "a b c")

    def test_preview_none_and_non_string(self):
        self.assertEqual(ui_store.preview_text(None), "")
        self.assertEqual(ui_store.preview_text(123), "")

    def test_short_id(self):
        self.assertEqual(ui_store.short_id("abcdefghij"), "abcdefgh")
        self.assertEqual(ui_store.short_id("abc"), "abc")
        self.assertEqual(ui_store.short_id(None), "")

    def test_parse_iso_variants(self):
        self.assertAlmostEqual(
            ui_store.parse_iso_to_epoch("2026-11-15T10:00:00Z"),
            ui_store.parse_iso_to_epoch("2026-11-15T10:00:00+00:00"))
        self.assertIsNone(ui_store.parse_iso_to_epoch("không phải ngày"))
        self.assertIsNone(ui_store.parse_iso_to_epoch(""))
        self.assertIsNone(ui_store.parse_iso_to_epoch(None))

    def test_format_helpers_shape(self):
        self.assertRegex(ui_store.format_hms(NOW), r"^\d{2}:\d{2}:\d{2}$")
        self.assertRegex(ui_store.format_day_time(NOW),
                         r"^\d{2}/\d{2} \d{2}:\d{2}$")
        self.assertEqual(ui_store.format_hms(None), "--:--:--")


class TestRegistryAndConfig(StoreFixture):
    def test_load_registry_missing_returns_empty(self):
        self.assertEqual(ui_store.load_registry(self.root),
                         {"version": 1, "bots": {}})

    def test_save_and_load_roundtrip(self):
        data = {"version": 1, "bots": {"bot-a": {"enabled": False}}}
        ui_store.save_registry(self.root, data)
        self.assertEqual(ui_store.load_registry(self.root), data)

    def test_modify_registry_atomic(self):
        self.write_registry({})
        ui_store.modify_registry(
            self.root,
            lambda data: data["bots"].update({"bot-a": {"enabled": True}}))
        loaded = ui_store.load_registry(self.root)
        self.assertTrue(loaded["bots"]["bot-a"]["enabled"])

    def test_read_bot_config_missing_returns_empty_dict(self):
        self.assertEqual(ui_store.read_bot_config(self.root, "bot-a"), {})

    def test_read_allowlist_missing_returns_none(self):
        self.assertIsNone(ui_store.read_allowlist(self.root, "bot-a"))

    def test_write_config_and_allowlist_roundtrip_mode_600(self):
        ui_store.write_bot_config(self.root, "bot-a", {"platform": "zalo"})
        ui_store.write_allowlist(self.root, "bot-a", {"allowed_chats": ["c1"]})
        self.assertEqual(
            ui_store.read_bot_config(self.root, "bot-a")["platform"], "zalo")
        self.assertEqual(
            ui_store.read_allowlist(self.root, "bot-a")["allowed_chats"],
            ["c1"])
        for name in ("bot-a.json", "bot-a.allowlist.json"):
            mode = stat.S_IMODE(
                (self.root / "config" / name).stat().st_mode)
            self.assertEqual(mode, 0o600, name)

    def test_fetched_seq_prefers_served_seq(self):
        state = {"bot-a": {"served_seq": 7, "last_fetched_seq": 5}}
        self.assertEqual(ui_store.fetched_seq_for(state, "bot-a"), 7)
        state = {"bot-a": {"last_fetched_seq": 5}}
        self.assertEqual(ui_store.fetched_seq_for(state, "bot-a"), 5)
        self.assertEqual(ui_store.fetched_seq_for({}, "bot-a"), 0)

    def test_capability_bot_id(self):
        self.assertEqual(
            ui_store.capability_bot_id({"result": {"id": 123}}), "123")
        self.assertEqual(
            ui_store.capability_bot_id({"id": "999"}), "999")
        self.assertIsNone(ui_store.capability_bot_id({}))
        self.assertIsNone(ui_store.capability_bot_id(None))

    def test_read_platform_endpoints(self):
        self.assertEqual(ui_store.read_platform_endpoints(self.root), {})
        (self.root / "ui-config" / "platform_endpoints.json").write_text(
            json.dumps({"zalo": "http://127.0.0.1:9", "telegram": "",
                        "other": "x"}))
        self.assertEqual(
            ui_store.read_platform_endpoints(self.root),
            {"zalo": "http://127.0.0.1:9"})


class TestSyncStatus(StoreFixture):
    def test_no_replies_file_is_g3a(self):
        sync = ui_store.sync_status(self.root, "bot-a", NOW)
        self.assertEqual(sync["mode"], "g3a")
        self.assertFalse(sync["fallback"])
        self.assertEqual(sync["replies_count"], 0)

    def test_empty_replies_file_is_g3a(self):
        self.write_replies("bot-a", [])
        sync = ui_store.sync_status(self.root, "bot-a", NOW)
        self.assertEqual(sync["mode"], "g3a")

    def test_fresh_replies_is_g3b(self):
        self.write_replies("bot-a", [_reply_row("d1", NOW - 60)])
        sync = ui_store.sync_status(self.root, "bot-a", NOW)
        self.assertEqual(sync["mode"], "g3b")
        self.assertEqual(sync["replies_count"], 1)

    def test_stale_replies_falls_back_to_g3a(self):
        self.write_replies("bot-a", [_reply_row("d1", NOW - 3600)])
        path = self.root / "data" / "bot-a" / "replies.jsonl"
        os.utime(path, (NOW - 3600, NOW - 3600))
        sync = ui_store.sync_status(self.root, "bot-a", NOW)
        self.assertEqual(sync["mode"], "g3a")
        self.assertTrue(sync["fallback"])


class TestIncomingStatus(unittest.TestCase):
    def test_new_vs_fetched_labels_exact_words(self):
        label, _ = ui_store.incoming_status(5, 3, NOW, NOW)
        self.assertEqual(label, STATUS_NEW)
        self.assertEqual(STATUS_NEW, "Mới nhận — Muse chưa lấy")
        label, _ = ui_store.incoming_status(3, 3, NOW, NOW)
        self.assertEqual(label, STATUS_FETCHED)
        self.assertEqual(STATUS_FETCHED, "Muse đã lấy")

    def test_age_label_only_from_one_minute(self):
        _, age = ui_store.incoming_status(5, 3, NOW - 30, NOW)
        self.assertIsNone(age)
        _, age = ui_store.incoming_status(5, 3, NOW - 90, NOW)
        self.assertEqual(age, "Tồn 1 phút")
        _, age = ui_store.incoming_status(5, 3, NOW - 3600, NOW)
        # L8 (nhóm B): 60 phút giờ hiện "Tồn 1 giờ", không còn
        # "Tồn 60 phút" — cập nhật assertion theo định dạng mới.
        self.assertEqual(age, "Tồn 1 giờ")

    def test_g3a_notice_words(self):
        self.assertIn("chỉ hiện tin nhắn gửi tới bot", G3A_NOTICE)
        self.assertIn("chưa chắc đã trả lời xong", G3A_NOTICE)


class TestMergedHistory(StoreFixture):
    def test_g3a_shows_only_incoming(self):
        self.write_queue("bot-a", [
            _queue_row(1, NOW - 60), _queue_row(2, NOW - 30)])
        self.write_fetch_state({"bot-a": {"served_seq": 1}})
        items, total, page, pages, sync = ui_store.merged_history(
            self.root, "bot-a", now=NOW)
        self.assertEqual(sync["mode"], "g3a")
        self.assertEqual(total, 2)
        self.assertTrue(all(i["kind"] == "in" for i in items))
        self.assertEqual(items[0]["seq"], 2)
        self.assertEqual(items[0]["fetch_label"], STATUS_NEW)
        self.assertEqual(items[1]["fetch_label"], STATUS_FETCHED)
        # CẤM trạng thái bịa ở GĐ3a.
        for banned in ("đã trả lời", "đang chờ xử lý", "đang trả lời",
                       "bị loại", "lỗi xử lý"):
            for item in items:
                self.assertNotIn(banned, item["status"])

    def test_g3b_merges_and_pairs(self):
        self.write_queue("bot-a", [
            _queue_row(1, NOW - 120), _queue_row(2, NOW - 60)])
        self.write_replies("bot-a", [_reply_row("d1", NOW - 30)])
        self.write_fetch_state({"bot-a": {"served_seq": 2}})
        items, total, _, _, sync = ui_store.merged_history(
            self.root, "bot-a", now=NOW)
        self.assertEqual(sync["mode"], "g3b")
        self.assertEqual(total, 3)
        self.assertEqual(items[0]["kind"], "out")
        self.assertEqual(items[0]["text"], "trả lời đây")
        incoming = [i for i in items if i["kind"] == "in"]
        paired = {i["seq"]: i["paired"] for i in incoming}
        self.assertTrue(paired[1])
        self.assertFalse(paired[2])
        # Trả lời kế thừa tên chat từ tin đến đã ghép cặp.
        self.assertEqual(items[0]["chat_title"], "Nhóm 1")

    def test_g3b_unpaired_chip_constant(self):
        self.assertEqual(
            CHIP_NO_REPLY_SEEN,
            "chưa thấy trả lời trên UI — xem trong cuộc trò chuyện")

    def test_pagination(self):
        rows = [_queue_row(i, NOW - i) for i in range(1, 8)]
        self.write_queue("bot-a", rows)
        items, total, page, pages, _ = ui_store.merged_history(
            self.root, "bot-a", now=NOW, page=2, per_page=3)
        self.assertEqual((total, page, pages), (7, 2, 3))
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0]["seq"], 4)

    def test_chat_filter(self):
        self.write_queue("bot-a", [
            _queue_row(1, NOW - 60, chat_id="chat1"),
            _queue_row(2, NOW - 30, chat_id="chat2")])
        items, total, _, _, _ = ui_store.merged_history(
            self.root, "bot-a", now=NOW, chat_filter="chat2")
        self.assertEqual(total, 1)
        self.assertEqual(items[0]["chat_id"], "chat2")

    def test_status_filter(self):
        self.write_queue("bot-a", [
            _queue_row(1, NOW - 60), _queue_row(2, NOW - 30)])
        self.write_fetch_state({"bot-a": {"served_seq": 1}})
        items, total, _, _, _ = ui_store.merged_history(
            self.root, "bot-a", now=NOW, status_filter="new")
        self.assertEqual(total, 1)
        self.assertEqual(items[0]["seq"], 2)

    def test_bad_jsonl_lines_skipped(self):
        path = self.root / "data" / "bot-a" / "queue.jsonl"
        path.write_text('{"seq": 1, "received_at": "%s", "event_id": "e1", '
                        '"record": {"chat_id": "c", "text": "ok"}}\n'
                        'dòng hỏng\n{"seq": 2}\n' % _iso(NOW - 10),
                        encoding="utf-8")
        items, total, _, _, _ = ui_store.merged_history(
            self.root, "bot-a", now=NOW)
        self.assertEqual(total, 2)


class TestActivityFeed(StoreFixture):
    def test_feed_merges_bots_newest_first_limited(self):
        (self.root / "data" / "bot-b").mkdir(parents=True)
        self.write_queue("bot-a", [_queue_row(1, NOW - 100)])
        self.write_queue("bot-b", [_queue_row(1, NOW - 10)])
        feed = ui_store.activity_feed(self.root, ["bot-a", "bot-b"],
                                      now=NOW, limit=1)
        self.assertEqual(len(feed), 1)
        self.assertEqual(feed[0]["bot_id"], "bot-b")
        self.assertLessEqual(len(ui_store.activity_feed(
            self.root, ["bot-a", "bot-b"], now=NOW)), ACTIVITY_LIMIT)


class TestAlertsAndSummary(StoreFixture):
    def _entry(self, **overrides):
        entry = {"bot_id": "bot-a", "platform": "zalo",
                 "display_name": "Bot A", "enabled": True, "paused": False,
                 "awaiting_muse_sync": False,
                 "token_pending_verification": False}
        entry.update(overrides)
        return entry

    def test_healthy_bot_no_alerts(self):
        self.write_state("bot-a")
        summary = ui_store.bot_summary(self.root, "bot-a", self._entry(),
                                       now=NOW, unit_state="active")
        self.assertEqual(summary["alerts"], [])
        self.assertFalse(summary["stale"])
        self.assertEqual(summary["platform"], "zalo")

    def test_dead_bot_red_alert(self):
        self.write_state("bot-a", updated_at=_iso(NOW - 1000),
                         last_poll_at=_iso(NOW - 1000))
        summary = ui_store.bot_summary(self.root, "bot-a", self._entry(),
                                       now=NOW, unit_state="active")
        keys = {a["key"]: a["level"] for a in summary["alerts"]}
        self.assertEqual(keys.get("dead"), "red")
        self.assertTrue(summary["stale"])

    def test_stale_bot_yellow_alert(self):
        self.write_state("bot-a", updated_at=_iso(NOW - 400),
                         last_poll_at=_iso(NOW - 400))
        summary = ui_store.bot_summary(self.root, "bot-a", self._entry(),
                                       now=NOW, unit_state="active")
        keys = {a["key"]: a["level"] for a in summary["alerts"]}
        self.assertEqual(keys.get("stale"), "yellow")
        self.assertNotIn("dead", keys)

    def test_token_alert_on_wait_token(self):
        self.write_state("bot-a", token_state="WAIT_TOKEN")
        summary = ui_store.bot_summary(self.root, "bot-a", self._entry(),
                                       now=NOW, unit_state="active")
        keys = {a["key"]: a["level"] for a in summary["alerts"]}
        self.assertEqual(keys.get("token"), "red")
        self.assertTrue(summary["flag_401"])

    def test_rate_limit_yellow_alert(self):
        self.write_state("bot-a", last_error_class="RATE_LIMITED")
        summary = ui_store.bot_summary(self.root, "bot-a", self._entry(),
                                       now=NOW, unit_state="active")
        keys = {a["key"]: a["level"] for a in summary["alerts"]}
        self.assertEqual(keys.get("rate"), "yellow")

    def test_unit_inactive_red_alert(self):
        self.write_state("bot-a")
        summary = ui_store.bot_summary(self.root, "bot-a", self._entry(),
                                       now=NOW, unit_state="inactive")
        keys = {a["key"]: a["level"] for a in summary["alerts"]}
        self.assertEqual(keys.get("unit"), "red")

    def test_disabled_bot_no_health_alerts(self):
        self.write_state("bot-a", updated_at=_iso(NOW - 5000),
                         token_state="WAIT_TOKEN")
        summary = ui_store.bot_summary(
            self.root, "bot-a", self._entry(enabled=False),
            now=NOW, unit_state="inactive")
        keys = {a["key"] for a in summary["alerts"]}
        self.assertNotIn("dead", keys)
        self.assertNotIn("token", keys)
        self.assertNotIn("unit", keys)

    def test_backlog_alert_threshold(self):
        self.write_state("bot-a", queue_latest_seq=12)
        self.write_fetch_state({"bot-a": {"served_seq": 2}})
        summary = ui_store.bot_summary(self.root, "bot-a", self._entry(),
                                       now=NOW, unit_state="active")
        self.assertEqual(summary["backlog_estimate"], 10)
        keys = {a["key"]: a["level"] for a in summary["alerts"]}
        self.assertEqual(keys.get("backlog"), "yellow")

    def test_sync_fallback_alert(self):
        self.write_state("bot-a")
        self.write_replies("bot-a", [_reply_row("d1", NOW - 3600)])
        path = self.root / "data" / "bot-a" / "replies.jsonl"
        os.utime(path, (NOW - 3600, NOW - 3600))
        summary = ui_store.bot_summary(self.root, "bot-a", self._entry(),
                                       now=NOW, unit_state="active")
        keys = {a["key"] for a in summary["alerts"]}
        self.assertIn("sync", keys)

    def test_pending_and_awaiting_alerts(self):
        self.write_state("bot-a")
        summary = ui_store.bot_summary(
            self.root, "bot-a",
            self._entry(token_pending_verification=True,
                        awaiting_muse_sync=True),
            now=NOW, unit_state="active")
        keys = {a["key"] for a in summary["alerts"]}
        self.assertIn("token-pending", keys)
        self.assertIn("awaiting-sync", keys)

    def test_last_message_preview_40_chars(self):
        self.write_state("bot-a")
        self.write_queue("bot-a", [_queue_row(1, NOW - 10, text="x" * 100)])
        summary = ui_store.bot_summary(self.root, "bot-a", self._entry(),
                                       now=NOW, unit_state="active")
        self.assertEqual(summary["last_message"]["preview"], "x" * 40 + "…")

    def test_has_allowlist_flag(self):
        self.write_state("bot-a")
        summary = ui_store.bot_summary(self.root, "bot-a", self._entry(),
                                       now=NOW, unit_state="active")
        self.assertFalse(summary["has_allowlist"])
        ui_store.write_allowlist(self.root, "bot-a", {"allowed_chats": []})
        summary = ui_store.bot_summary(self.root, "bot-a", self._entry(),
                                       now=NOW, unit_state="active")
        self.assertTrue(summary["has_allowlist"])


class TestAlertSeenTracking(StoreFixture):
    def _summaries(self, keys):
        return [{"bot_id": "bot-a",
                 "alerts": [{"key": k, "level": "red", "text": k}
                            for k in keys]}]

    def test_unseen_counts_until_detail_viewed(self):
        summaries = self._summaries(["dead"])
        ui_store.update_alert_state(self.root, summaries, NOW)
        self.assertEqual(ui_store.count_unseen_alerts(self.root, summaries), 1)
        ui_store.mark_alerts_seen(self.root, "bot-a", ["dead"], NOW + 10)
        self.assertEqual(ui_store.count_unseen_alerts(self.root, summaries), 0)

    def test_reappearing_alert_counts_again(self):
        summaries = self._summaries(["dead"])
        ui_store.update_alert_state(self.root, summaries, NOW)
        ui_store.mark_alerts_seen(self.root, "bot-a", ["dead"], NOW + 10)
        # Cảnh báo hết rồi xuất hiện lại sau đó.
        ui_store.update_alert_state(self.root, self._summaries([]), NOW + 20)
        ui_store.update_alert_state(self.root, summaries, NOW + 30)
        self.assertEqual(ui_store.count_unseen_alerts(self.root, summaries), 1)


class TestRedact(unittest.TestCase):
    def test_bearer_after_authorization_fully_redacted(self):
        out = ui_store.redact_log_line("Authorization: Bearer SECRETXYZ")
        self.assertNotIn("SECRETXYZ", out)
        self.assertIn("[REDACTED]", out)

    def test_authorization_token_redacted(self):
        out = ui_store.redact_log_line("Authorization: TOKEN123")
        self.assertNotIn("TOKEN123", out)

    def test_bot_url_token_redacted(self):
        out = ui_store.redact_log_line("GET /bot123456:ABCDEF/getMe")
        self.assertNotIn("ABCDEF", out)
        self.assertIn("/bot[REDACTED]/", out)

    def test_long_line_truncated(self):
        out = ui_store.redact_log_line("x" * 600)
        self.assertEqual(len(out), 501)

    def test_normal_line_unchanged(self):
        self.assertEqual(ui_store.redact_log_line("poll ok seq=3"),
                         "poll ok seq=3")


if __name__ == "__main__":
    unittest.main()
