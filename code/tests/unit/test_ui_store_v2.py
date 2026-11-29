#!/usr/bin/env python3
"""Test V2 cho tầng dữ liệu UI: đếm/dải số, ước lượng quota, sắp xếp
thẻ, sự kiện + xác nhận cảnh báo, mẫu lần lấy tin, thống kê ngày,
danh sách chat, lọc hoạt động. unittest, stdlib-only."""

import json
import tempfile
import time
import unittest
from pathlib import Path

from pc.ui import ui_store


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


class StoreFixtureV2(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "config").mkdir()
        (self.root / "data" / "bot-a").mkdir(parents=True)
        (self.root / "data" / "bot-b").mkdir(parents=True)
        (self.root / "ui-config").mkdir()
        self.now = time.time()
        self.write_config("bot-a", "zalo", "Bot A")
        self.write_config("bot-b", "telegram", "Bot B")
        self.write_fetch_state({"bot-a": {"served_seq": 0},
                                "bot-b": {"served_seq": 0}})

    def write_config(self, bot_id, platform, display_name):
        (self.root / "config" / ("%s.json" % bot_id)).write_text(json.dumps({
            "bot_id": bot_id, "platform": platform,
            "display_name": display_name, "bot_kind": "one_to_one",
            "group_privacy": "on"}))

    def write_state(self, bot_id, **overrides):
        state = {
            "token_state": "ok",
            "last_poll_ok": True,
            "last_poll_at": _iso(self.now - 30),
            "updated_at": _iso(self.now - 30),
            "queue_latest_seq": 0,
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

    def summary(self, bot_id, alerts):
        return {"bot_id": bot_id, "display_name": bot_id,
                "platform": "zalo", "alerts": alerts}


class TestCounters(StoreFixtureV2):
    def test_today_and_week_windows(self):
        day_start = ui_store._local_day_start(self.now)
        rows = [
            _queue_row(1, day_start + 3600),           # hôm nay
            _queue_row(2, day_start - 3600),           # hôm qua
            _queue_row(3, day_start - 5 * 86400 - 60),  # 6 ngày trước
            _queue_row(4, day_start - 7 * 86400 - 60),  # 8 ngày trước
        ]
        self.write_queue("bot-a", rows)
        counters = ui_store.bot_counters(self.root, "bot-a", now=self.now)
        self.assertEqual(counters["today_in"], 1)
        self.assertEqual(counters["week_in"], 3)

    def test_sent_dead_counts_only_known_statuses(self):
        self.write_replies("bot-a", [
            _reply_row("r1", self.now - 60, status="sent"),
            _reply_row("r2", self.now - 50, status="dead"),
            _reply_row("r3", self.now - 40, status="failed"),
            _reply_row("r4", self.now - 30, status="weird"),
        ])
        counters = ui_store.bot_counters(self.root, "bot-a", now=self.now)
        self.assertEqual(counters["sent_total"], 1)
        self.assertEqual(counters["dead_total"], 1)

    def test_month_received_gated_by_fetched_seq(self):
        month_start = ui_store._local_month_start(self.now)
        self.write_fetch_state({"bot-a": {"served_seq": 2}})
        self.write_queue("bot-a", [
            _queue_row(1, month_start + 3600),
            _queue_row(2, month_start + 7200),
            _queue_row(3, month_start + 10800),  # chưa lấy -> không đếm
            _queue_row(4, month_start - 3600),   # tháng trước -> không đếm
        ])
        counters = ui_store.bot_counters(self.root, "bot-a", now=self.now)
        self.assertEqual(counters["month_received"], 2)

    def test_count_stats_aggregates_bots(self):
        self.write_state("bot-a", queue_latest_seq=5)
        self.write_state("bot-b", queue_latest_seq=3)
        self.write_fetch_state({"bot-a": {"served_seq": 2},
                                "bot-b": {"served_seq": 3}})
        self.write_queue("bot-a", [_queue_row(1, self.now - 60)])
        self.write_queue("bot-b", [_queue_row(1, self.now - 60)])
        self.write_replies("bot-a", [_reply_row("r1", self.now - 30)])
        totals = ui_store.count_stats(self.root, ["bot-a", "bot-b"],
                                      now=self.now)
        self.assertEqual(totals["today_in"], 2)
        self.assertEqual(totals["sent"], 1)
        self.assertEqual(totals["backlog"], 3)  # (5-2) + (3-3)


class TestQuota(StoreFixtureV2):
    def test_quota_none_for_telegram(self):
        self.assertIsNone(ui_store.quota_estimate(
            self.root, "bot-b", "telegram", now=self.now))

    def test_quota_counts_both_directions_in_month(self):
        month_start = ui_store._local_month_start(self.now)
        self.write_fetch_state({"bot-a": {"served_seq": 5}})
        self.write_queue("bot-a", [_queue_row(1, month_start + 60)])
        self.write_replies("bot-a", [
            _reply_row("r1", month_start + 120, status="sent"),
            _reply_row("r2", month_start - 60, status="sent"),  # tháng trước
            _reply_row("r3", month_start + 180, status="dead"),  # không đếm
        ])
        quota = ui_store.quota_estimate(self.root, "bot-a", "zalo",
                                        now=self.now)
        self.assertEqual(quota["used"], 2)
        self.assertEqual(quota["limit"], 3000)
        self.assertFalse(quota["warn"])

    def test_quota_warn_at_80_percent(self):
        counters = {"month_received": 2400, "month_sent": 0}
        quota = ui_store.quota_estimate_from_counters(counters, "zalo")
        self.assertEqual(quota["pct"], 80)
        self.assertTrue(quota["warn"])
        counters = {"month_received": 2399, "month_sent": 0}
        quota = ui_store.quota_estimate_from_counters(counters, "zalo")
        self.assertFalse(quota["warn"])


class TestSortSummaries(unittest.TestCase):
    def test_problem_bots_first_then_name_case_insensitive(self):
        summaries = [
            {"bot_id": "b2", "display_name": "Banana", "alerts": []},
            {"bot_id": "b1", "display_name": "Zebra",
             "alerts": [{"key": "stale"}]},
            {"bot_id": "b3", "display_name": "apple", "alerts": []},
            {"bot_id": "b4", "display_name": "apple", "alerts": []},
        ]
        ordered = ui_store.sort_summaries(summaries)
        self.assertEqual([s["bot_id"] for s in ordered],
                         ["b1", "b3", "b4", "b2"])


class TestAlertEvents(StoreFixtureV2):
    def test_raise_once_then_clear(self):
        alert = {"key": "stale", "level": "yellow", "text": "Chậm lấy tin"}
        ui_store.update_alert_state(
            self.root, [self.summary("bot-a", [alert])], self.now)
        ui_store.update_alert_state(
            self.root, [self.summary("bot-a", [alert])], self.now + 60)
        events = ui_store.read_alert_events(self.root, self.now + 60)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["kind"], "raised")
        self.assertEqual(events[0]["level"], "yellow")
        ui_store.update_alert_state(
            self.root, [self.summary("bot-a", [])], self.now + 120)
        events = ui_store.read_alert_events(self.root, self.now + 120)
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["kind"], "cleared")
        self.assertEqual(events[0]["text"], "Chậm lấy tin")

    def test_old_format_state_file_tolerated(self):
        (self.root / "ui-config" / "alert_state.json").write_text(
            json.dumps({"bot-a": {"stale": self.now - 10}}))
        summaries = [self.summary(
            "bot-a", [{"key": "stale", "level": "yellow", "text": "X"}])]
        self.assertEqual(ui_store.count_unseen_alerts(self.root, summaries),
                         1)
        merged = ui_store.update_alert_state(self.root, summaries, self.now)
        self.assertEqual(merged["bot-a"]["stale"]["since"], self.now - 10)
        # Định dạng cũ không ghi sự kiện "raised" giả (đã có từ trước).
        self.assertEqual(ui_store.read_alert_events(self.root, self.now), [])

    def test_ack_hides_and_reappear_reopens(self):
        alert = {"key": "dead", "level": "red", "text": "Bot chết"}
        summaries = [self.summary("bot-a", [alert])]
        ui_store.update_alert_state(self.root, summaries, self.now)
        self.assertEqual(len(ui_store.open_alerts(
            self.root, summaries, self.now)), 1)
        ui_store.ack_alert(self.root, "bot-a", "dead", self.now + 5,
                           text="Bot chết")
        self.assertEqual(ui_store.open_alerts(
            self.root, summaries, self.now + 5), [])
        # Mất rồi xuất hiện lại -> mốc since mới hơn mốc ack -> mở lại.
        ui_store.update_alert_state(self.root, [self.summary("bot-a", [])],
                                    self.now + 10)
        ui_store.update_alert_state(self.root, summaries, self.now + 20)
        self.assertEqual(len(ui_store.open_alerts(
            self.root, summaries, self.now + 20)), 1)

    def test_ack_invalid_key_raises(self):
        with self.assertRaises(ValueError):
            ui_store.ack_alert(self.root, "bot-a", "bogus-key", self.now)

    def test_ack_marks_seen_too(self):
        alert = {"key": "stale", "level": "yellow", "text": "X"}
        summaries = [self.summary("bot-a", [alert])]
        ui_store.update_alert_state(self.root, summaries, self.now)
        self.assertEqual(ui_store.count_unseen_alerts(self.root, summaries),
                         1)
        ui_store.ack_alert(self.root, "bot-a", "stale", self.now + 5)
        self.assertEqual(ui_store.count_unseen_alerts(
            self.root, summaries), 0)

    def test_read_events_filters_old_and_malformed(self):
        path = self.root / "ui-config" / "alert_events.jsonl"
        rows = [
            {"ts": self.now - 40 * 86400, "kind": "raised",
             "bot_id": "bot-a", "key": "stale", "text": "cũ"},
            {"ts": self.now - 60, "kind": "raised", "bot_id": "bot-a",
             "key": "stale", "text": "mới", "level": "yellow"},
            {"ts": self.now - 30, "kind": "bogus", "bot_id": "bot-a",
             "key": "stale", "text": "lạ"},
            {"kind": "raised", "bot_id": "bot-a", "key": "stale"},
            {"ts": self.now - 10, "kind": "raised", "bot_id": "bot-b",
             "key": "dead", "text": "bot-b", "level": "red"},
        ]
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))
        events = ui_store.read_alert_events(self.root, self.now)
        self.assertEqual([e["text"] for e in events], ["bot-b", "mới"])
        events = ui_store.read_alert_events(self.root, self.now,
                                            bot_id="bot-a")
        self.assertEqual(len(events), 1)

    def test_prune_on_append(self):
        path = self.root / "ui-config" / "alert_events.jsonl"
        path.write_text(json.dumps(
            {"ts": self.now - 40 * 86400, "kind": "raised",
             "bot_id": "bot-a", "key": "stale", "text": "cũ"}) + "\n")
        alert = {"key": "dead", "level": "red", "text": "mới"}
        ui_store.update_alert_state(
            self.root, [self.summary("bot-a", [alert])], self.now)
        kept = [json.loads(line) for line in
                path.read_text().splitlines() if line.strip()]
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["text"], "mới")


class TestPollSamples(StoreFixtureV2):
    def _summary(self, enabled=True, last_poll_ok=True, age=30):
        return {"enabled": enabled, "last_poll_ok": last_poll_ok,
                "state_age_seconds": age}

    def test_throttle_five_minutes(self):
        ui_store.record_poll_sample(self.root, "bot-a",
                                    self._summary(), self.now)
        ui_store.record_poll_sample(self.root, "bot-a",
                                    self._summary(), self.now + 60)
        self.assertEqual(len(ui_store.read_poll_samples(
            self.root, "bot-a", self.now + 60)), 1)
        ui_store.record_poll_sample(self.root, "bot-a",
                                    self._summary(), self.now + 301)
        self.assertEqual(len(ui_store.read_poll_samples(
            self.root, "bot-a", self.now + 301)), 2)

    def test_skip_disabled_bot(self):
        ui_store.record_poll_sample(self.root, "bot-a",
                                    self._summary(enabled=False), self.now)
        self.assertFalse((self.root / "ui-config" / "poll_history"
                          / "bot-a.jsonl").exists())

    def test_status_mapping(self):
        self.assertEqual(ui_store.poll_sample_status(self._summary()), "ok")
        self.assertEqual(ui_store.poll_sample_status(
            self._summary(age=301)), "stale")
        self.assertEqual(ui_store.poll_sample_status(
            self._summary(age=901)), "dead")
        self.assertEqual(ui_store.poll_sample_status(
            self._summary(last_poll_ok=False)), "dead")
        self.assertEqual(ui_store.poll_sample_status(
            self._summary(age=None)), "unknown")

    def test_prune_older_than_seven_days(self):
        path = self.root / "ui-config" / "poll_history" / "bot-a.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(
            {"ts": self.now - 8 * 86400, "status": "ok",
             "age_seconds": 10}) + "\n")
        ui_store.record_poll_sample(self.root, "bot-a",
                                    self._summary(), self.now)
        samples = ui_store.read_poll_samples(self.root, "bot-a", self.now)
        self.assertEqual(len(samples), 1)
        self.assertEqual(samples[0]["ts"], self.now)

    def test_read_chronological_and_limited(self):
        path = self.root / "ui-config" / "poll_history" / "bot-a.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = [{"ts": self.now - 100, "status": "ok", "age_seconds": 1},
                {"ts": self.now - 50, "status": "stale", "age_seconds": 400},
                {"ts": self.now, "status": "ok", "age_seconds": 1}]
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))
        samples = ui_store.read_poll_samples(self.root, "bot-a", self.now,
                                             limit=2)
        self.assertEqual([s["status"] for s in samples], ["stale", "ok"])


class TestDailyStatsAndChats(StoreFixtureV2):
    def test_daily_stats_buckets(self):
        day_start = ui_store._local_day_start(self.now)
        self.write_queue("bot-a", [
            _queue_row(1, day_start + 60),
            _queue_row(2, day_start + 120),
            _queue_row(3, day_start - 3600),
        ])
        self.write_replies("bot-a", [
            _reply_row("r1", day_start + 180, status="sent"),
            _reply_row("r2", day_start - 1800, status="dead"),
        ])
        days = ui_store.daily_stats(self.root, "bot-a", self.now, days=3)
        self.assertEqual(len(days), 3)
        self.assertEqual(days[0]["incoming"], 2)
        self.assertEqual(days[0]["sent"], 1)
        self.assertEqual(days[0]["dead"], 0)
        self.assertEqual(days[1]["incoming"], 1)
        self.assertEqual(days[1]["dead"], 1)
        self.assertEqual(days[2]["incoming"], 0)

    def test_list_chats_sorted_with_opaque_keys(self):
        self.write_queue("bot-a", [
            _queue_row(1, self.now - 60, chat_id="chat-z", title="Zulu"),
            _queue_row(2, self.now - 30, chat_id="chat-a", title="Alpha"),
            _queue_row(3, self.now - 10, chat_id="chat-z", title="Zulu 2"),
        ])
        chats = ui_store.list_chats(self.root, "bot-a")
        self.assertEqual([c["title"] for c in chats], ["Alpha", "Zulu 2"])
        self.assertEqual(len(chats[0]["key"]), 16)
        self.assertNotIn("chat-a", chats[0]["key"])
        resolved = ui_store.resolve_chat_filter(
            self.root, "bot-a", chats[0]["key"])
        self.assertEqual(resolved, "chat-a")
        self.assertIsNone(ui_store.resolve_chat_filter(
            self.root, "bot-a", "0123456789abcdef"))
        self.assertIsNone(ui_store.resolve_chat_filter(
            self.root, "bot-a", ""))


class TestFeedFilters(StoreFixtureV2):
    def setUp(self):
        super().setUp()
        self.write_fetch_state({"bot-a": {"served_seq": 1},
                                "bot-b": {"served_seq": 0}})
        self.write_queue("bot-a", [
            _queue_row(1, self.now - 3600, text="tin đã lấy cũ"),
            _queue_row(2, self.now - 600, text="tin tồn lâu"),
            _queue_row(3, self.now - 60, text="tin mới"),
        ])
        self.write_replies("bot-a", [
            _reply_row("r1", self.now - 30, status="sent",
                       text="trả lời ok"),
            _reply_row("r2", self.now - 20, status="dead",
                       text="thư chết đây"),
        ])
        self.write_queue("bot-b", [
            _queue_row(1, self.now - 50, text="tin telegram"),
        ])

    def test_platform_filter(self):
        items = ui_store.activity_feed(self.root, ["bot-a", "bot-b"],
                                       now=self.now, platforms={"zalo"})
        self.assertTrue(items)
        self.assertTrue(all(i["platform"] == "zalo" for i in items))

    def test_direction_filter(self):
        items = ui_store.activity_feed(self.root, ["bot-a"], now=self.now,
                                       direction="out")
        self.assertTrue(items)
        self.assertTrue(all(i["kind"] == "out" for i in items))

    def test_attention_rule(self):
        items = ui_store.activity_feed(self.root, ["bot-a"], now=self.now)
        by_text = {i["text"]: i for i in items}
        # Chưa lấy + tồn >3 phút -> chú ý; đã lấy dù cũ -> không.
        self.assertTrue(by_text["tin tồn lâu"]["attention"])
        self.assertFalse(by_text["tin đã lấy cũ"]["attention"])
        self.assertFalse(by_text["tin mới"]["attention"])
        self.assertTrue(by_text["thư chết đây"]["attention"])
        self.assertFalse(by_text["trả lời ok"]["attention"])
        attention = ui_store.activity_feed(
            self.root, ["bot-a"], now=self.now, attention_only=True)
        self.assertEqual({i["text"] for i in attention},
                         {"tin tồn lâu", "thư chết đây"})

    def test_query_only_searches_displayed_window(self):
        # Cửa sổ 2 dòng mới nhất: "thư chết đây", "trả lời ok".
        items = ui_store.activity_feed(self.root, ["bot-a"], now=self.now,
                                       limit=2, query="tin tồn lâu")
        self.assertEqual(items, [])
        items = ui_store.activity_feed(self.root, ["bot-a"], now=self.now,
                                       limit=2, query="trả lời")
        self.assertEqual([i["text"] for i in items], ["trả lời ok"])

    def test_query_matches_chat_title_case_insensitive(self):
        items = ui_store.activity_feed(self.root, ["bot-a", "bot-b"],
                                       now=self.now, query="NHÓM 1")
        self.assertTrue(items)
        self.assertTrue(all(i["chat_title"] == "Nhóm 1" for i in items))


class TestBotSummaryV2Fields(StoreFixtureV2):
    def test_summary_carries_v2_fields(self):
        self.write_state("bot-a", queue_latest_seq=1)
        (self.root / "config" / "bot-a.allowlist.json").write_text(
            json.dumps({"allowed_chats": ["chat1", "chat2"],
                        "owner_sender_ids": ["o1"]}))
        self.write_queue("bot-a", [_queue_row(1, self.now - 60)])
        self.write_fetch_state({"bot-a": {"served_seq": 1}})
        summary = ui_store.bot_summary(
            self.root, "bot-a", {"platform": "zalo"}, now=self.now,
            unit_state="active")
        self.assertEqual(summary["today_in"], 1)
        self.assertEqual(summary["allowed_chat_count"], 2)
        self.assertIsNotNone(summary["quota"])
        self.assertEqual(summary["quota"]["used"], 1)


if __name__ == "__main__":
    unittest.main()
