#!/usr/bin/env python3
"""Test delivery + zalo_send + sender phía Muse.

zalo_send/sender chạy với máy chủ Zalo GIẢ trên localhost tạm (không
mạng thật, không token thật — chỉ chuỗi TEST_TOKEN_DUMMY_*).
unittest, stdlib-only. Chạy 1 lệnh từ `multibot-code/`:
    python3 -m unittest tests.unit.test_muse_delivery_sender -v
"""

import json
import os
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "muse-side"))
sys.path.insert(0, str(REPO_ROOT / "simulators"))

import delivery  # noqa: E402
import sender as sender_mod  # noqa: E402
import zalo_send  # noqa: E402
try:
    from fake_zalo_server import FakeZaloServer  # noqa: E402
except ImportError:
    # Cay PC khong co simulators/ (pham vi khac) — bo qua co
    # ly do thay vi loi nap module (don test 04/12/2026).
    raise unittest.SkipTest(
        "thieu simulators/fake_zalo_server.py trong cay nay "
        "(pham vi PC khong co) — bo qua test may chu Zalo gia")
from shared.errors import ErrorClass  # noqa: E402

TOKEN_A = "TEST_TOKEN_DUMMY_A"
TOKEN_B = "TEST_TOKEN_DUMMY_B"
NOW = 1793000000.0
FIXTURES = REPO_ROOT / "tests" / "fixtures"


class FakeClock:
    def __init__(self, start=NOW):
        self.now = start
        self.sleeps = []

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def _control_post(server, path, obj):
    data = json.dumps(obj).encode("utf-8")
    req = urllib.request.Request(
        server.base_url + path, data=data,
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _control_get(server, path):
    with urllib.request.urlopen(server.base_url + path, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))


class DeliveryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="delivery-test-")
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _enqueue(self, **kwargs):
        kwargs.setdefault("chat_id", "chat-1")
        kwargs.setdefault("kind", "text")
        kwargs.setdefault("text", "tin gia")
        kwargs.setdefault("now", NOW)
        return delivery.enqueue(self.root, "bot-a", **kwargs)

    def test_retry_ladder_delays(self):
        self.assertEqual(
            delivery.next_retry_delay(1, ErrorClass.RETRYABLE_NETWORK), 30)
        self.assertEqual(
            delivery.next_retry_delay(2, ErrorClass.RETRYABLE_NETWORK), 120)
        self.assertEqual(
            delivery.next_retry_delay(3, ErrorClass.RATE_LIMITED), 600)
        self.assertEqual(
            delivery.next_retry_delay(4, ErrorClass.RATE_LIMITED), 3600)
        self.assertEqual(
            delivery.next_retry_delay(5, ErrorClass.RETRYABLE_NETWORK), 14400)
        self.assertIsNone(
            delivery.next_retry_delay(6, ErrorClass.RETRYABLE_NETWORK))

    def test_retryable_follows_ladder_then_dead(self):
        entry = self._enqueue()
        result = delivery.mark_failed(
            self.root, "bot-a", entry["delivery_id"],
            ErrorClass.RETRYABLE_NETWORK, now=NOW)
        self.assertEqual(result["outcome"], "retry")
        self.assertEqual(result["entry"]["attempts"], 1)
        self.assertEqual(result["entry"]["next_retry_ts"], NOW + 30)
        # 4 lần nữa: attempts 2..5 vẫn retry; lần 6 -> chết.
        for expected_delay in (120, 600, 3600, 14400):
            result = delivery.mark_failed(
                self.root, "bot-a", entry["delivery_id"],
                ErrorClass.RETRYABLE_NETWORK, now=NOW + 1000)
            self.assertEqual(result["outcome"], "retry")
            self.assertEqual(result["delay"], expected_delay)
        result = delivery.mark_failed(
            self.root, "bot-a", entry["delivery_id"],
            ErrorClass.RETRYABLE_NETWORK, now=NOW + 2000)
        self.assertEqual(result["outcome"], "dead")
        self.assertEqual(result["reason"], "max_attempts")
        self.assertIsNone(
            delivery.get_entry(self.root, "bot-a", entry["delivery_id"]))
        dead = delivery.read_dead(self.root, "bot-a")
        self.assertEqual(len(dead), 1)
        self.assertNotIn("text", dead[0])  # dead.jsonl không chứa nội dung

    def test_permanent_dead_immediately(self):
        entry = self._enqueue()
        result = delivery.mark_failed(
            self.root, "bot-a", entry["delivery_id"],
            ErrorClass.PERMANENT, now=NOW)
        self.assertEqual(result["outcome"], "dead")
        self.assertEqual(result["entry"]["attempts"], 1)
        self.assertIsNone(
            delivery.get_entry(self.root, "bot-a", entry["delivery_id"]))

    def test_unknown_one_retry_then_dead(self):
        entry = self._enqueue()
        result = delivery.mark_failed(
            self.root, "bot-a", entry["delivery_id"],
            ErrorClass.UNKNOWN, now=NOW)
        self.assertEqual(result["outcome"], "retry")
        self.assertEqual(result["delay"], 60)
        result = delivery.mark_failed(
            self.root, "bot-a", entry["delivery_id"],
            ErrorClass.UNKNOWN, now=NOW + 61)
        self.assertEqual(result["outcome"], "dead")
        self.assertEqual(result["reason"], "unknown_after_retry")

    def test_expired_24h_dead(self):
        entry = self._enqueue(now=NOW - 25 * 3600)
        result = delivery.mark_failed(
            self.root, "bot-a", entry["delivery_id"],
            ErrorClass.RETRYABLE_NETWORK, now=NOW)
        self.assertEqual(result["outcome"], "dead")
        self.assertEqual(result["reason"], "expired_24h")

    def test_send_lock_exclusive_and_stale_takeover(self):
        import time

        entry = self._enqueue()
        did = entry["delivery_id"]
        self.assertTrue(delivery.acquire_send_lock(self.root, "bot-a", did))
        self.assertFalse(delivery.acquire_send_lock(self.root, "bot-a", did))
        self.assertTrue(delivery.release_send_lock(self.root, "bot-a", did))
        self.assertTrue(delivery.acquire_send_lock(self.root, "bot-a", did))
        # Làm già file khóa quá hạn lease (600s) thì được tiếp quản.
        lock_path = (self.root / "delivery" / "bot-a" / "send_locks"
                     / ("%s.lock" % did))
        old = time.time() - 700
        os.utime(lock_path, (old, old))
        self.assertTrue(delivery.acquire_send_lock(self.root, "bot-a", did))
        delivery.release_send_lock(self.root, "bot-a", did)

    def test_chunks_share_group_id_retry_per_chunk(self):
        group = delivery.new_group_id()
        first = self._enqueue(group_id=group, text="chunk 1")
        second = self._enqueue(group_id=group, text="chunk 2")
        self.assertEqual(first["group_id"], second["group_id"])
        delivery.mark_failed(
            self.root, "bot-a", first["delivery_id"],
            ErrorClass.PERMANENT, now=NOW)
        # Chunk 1 chết không ảnh hưởng chunk 2.
        self.assertIsNotNone(
            delivery.get_entry(self.root, "bot-a", second["delivery_id"]))

    def test_send_log_and_was_sent(self):
        entry = self._enqueue()
        self.assertFalse(
            delivery.was_sent(self.root, "bot-a", entry["delivery_id"]))
        delivery.mark_sent(
            self.root, "bot-a", entry["delivery_id"],
            message_id="fake-msg-1", now=NOW)
        self.assertTrue(
            delivery.was_sent(self.root, "bot-a", entry["delivery_id"]))
        self.assertIsNone(
            delivery.get_entry(self.root, "bot-a", entry["delivery_id"]))
        rows = delivery.read_send_log(self.root, "bot-a")
        self.assertEqual(rows[0]["message_id"], "fake-msg-1")
        self.assertNotIn("text", rows[0])  # send_log không chứa nội dung

    def test_due_entries(self):
        old = self._enqueue(now=NOW - 1000)
        delivery.update_entry(self.root, "bot-a", dict(
            old, next_retry_ts=NOW - 10))
        fresh = self._enqueue(now=NOW)
        due = delivery.due_entries(self.root, "bot-a", now=NOW)
        ids = [e["delivery_id"] for e in due]
        self.assertIn(old["delivery_id"], ids)
        self.assertNotIn(fresh["delivery_id"], ids)  # còn trong lease gửi


class ZaloSendTest(unittest.TestCase):
    def setUp(self):
        self.server = FakeZaloServer(tokens=[TOKEN_A, TOKEN_B])
        self.server.start()
        self.logs = []
        self.adapter = zalo_send.ZaloSendAdapter(
            self.server.base_url, TOKEN_A, "bot-a", log_fn=self.logs.append)

    def tearDown(self):
        self.server.stop()

    def test_cautious_count_emoji_equals_two(self):
        fixture = json.loads(
            (FIXTURES / "zalo_emoji_heavy.json").read_text(encoding="utf-8"))
        text = fixture["message"]["text"]
        self.assertEqual(len(text), 1050)
        self.assertEqual(zalo_send.cautious_len(text), 2050)

    def test_chunk_text_respects_1900_and_reconstructs(self):
        fixture = json.loads(
            (FIXTURES / "zalo_emoji_heavy.json").read_text(encoding="utf-8"))
        text = fixture["message"]["text"]
        chunks = zalo_send.chunk_text(text)
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            self.assertLessEqual(zalo_send.cautious_len(chunk), 1900)
        self.assertEqual("".join(chunks), text)
        # Văn bản ngắn -> 1 chunk nguyên vẹn.
        self.assertEqual(zalo_send.chunk_text("xin chao"), ["xin chao"])
        self.assertEqual(zalo_send.chunk_text(""), [])

    def test_chunk_prefers_whitespace(self):
        text = " ".join(["tu%d" % i for i in range(800)])
        chunks = zalo_send.chunk_text(text, limit=100)
        self.assertEqual("".join(chunks), text)
        for chunk in chunks[:-1]:
            # Cắt ở khoảng trắng: chunk trước kết thúc bằng khoảng trắng.
            self.assertTrue(chunk.endswith(" "))

    def test_send_message_returns_message_id(self):
        result = self.adapter.send_message("chat-1", "xin chao")
        self.assertTrue(result.ok)
        self.assertIsNotNone(result.message_id)
        self.assertTrue(result.message_id.startswith("fake-msg-"))
        sent = _control_get(self.server, "/__control/sent")
        self.assertEqual(len(sent["sent"]), 1)
        self.assertEqual(sent["sent"][0]["text"], "xin chao")

    def test_send_message_no_id_returns_none(self):
        _control_post(self.server, "/__control/config",
                      {"send_returns_message_id": False})
        result = self.adapter.send_message("chat-1", "xin chao")
        self.assertTrue(result.ok)
        self.assertIsNone(result.message_id)  # không giả định có id

    def test_send_message_too_long_permanent(self):
        result = self.adapter.send_message("chat-1", "x" * 2001)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_class, ErrorClass.PERMANENT)

    def test_send_photo_non_url_rejected_without_api_call(self):
        before = _control_get(self.server, "/__control/calls")["total"]
        result = self.adapter.send_photo("chat-1", "/duong/dan/anh.jpg")
        self.assertFalse(result.ok)
        self.assertTrue(result.local_rejection)
        self.assertEqual(result.error_class, ErrorClass.PERMANENT)
        after = _control_get(self.server, "/__control/calls")["total"]
        self.assertEqual(before, after)  # không gọi API
        result2 = self.adapter.send_photo(
            "chat-1", "https://example.invalid/anh.jpg", caption="chu thich")
        self.assertTrue(result2.ok)

    def test_send_document_rejected_without_api_call(self):
        before = _control_get(self.server, "/__control/calls")["total"]
        result = self.adapter.send_document("chat-1", local_path="/tmp/x.pdf")
        self.assertFalse(result.ok)
        self.assertTrue(result.local_rejection)
        self.assertEqual(
            _control_get(self.server, "/__control/calls")["total"], before)

    def test_reply_to_ignored_logged_once_per_bot(self):
        self.adapter.send_message("chat-1", "a", reply_to_message_id="m1")
        self.adapter.send_message("chat-1", "b", thread_id="t1")
        self.adapter.send_message("chat-1", "c", reply_to_message_id="m2")
        notices = [m for m in self.logs if "bo qua" in m]
        self.assertEqual(len(notices), 1)

    def test_send_chat_action(self):
        result = self.adapter.send_chat_action("chat-1")
        self.assertTrue(result.ok)
        sent = _control_get(self.server, "/__control/sent")
        self.assertEqual(len(sent["actions"]), 1)
        self.assertEqual(sent["actions"][0]["action"], "typing")

    def test_403_send_is_unknown(self):
        _control_post(self.server, "/__control/script",
                      {"method": "sendMessage", "mode": "403", "count": 1})
        result = self.adapter.send_message("chat-1", "xin chao")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_class, ErrorClass.UNKNOWN)

    def test_429_send_rate_limited_quota_suspect(self):
        _control_post(self.server, "/__control/script",
                      {"method": "sendMessage", "mode": "429", "count": 1})
        result = self.adapter.send_message("chat-1", "xin chao")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_class, ErrorClass.RATE_LIMITED)
        self.assertTrue(result.quota_suspect)


class SenderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="sender-test-")
        self.root = Path(self.tmp.name)
        self.server = FakeZaloServer(tokens=[TOKEN_A, TOKEN_B])
        self.server.start()
        self.clock = FakeClock()
        self.logs = []
        self.alerts = []
        self.tokens = {"bot-a": TOKEN_A, "bot-b": TOKEN_B}
        self.sender = sender_mod.Sender(
            self.root,
            token_provider=lambda bot_id: self.tokens.get(bot_id),
            base_url=self.server.base_url,
            now_fn=self.clock.time, sleep_fn=self.clock.sleep,
            log_fn=self.logs.append,
            alert_fn=lambda k, b, d: self.alerts.append((k, b, d)),
        )

    def tearDown(self):
        self.server.stop()
        self.tmp.cleanup()

    def _calls(self, method=None):
        calls = _control_get(self.server, "/__control/calls")["calls"]
        if method:
            return calls.get(method, 0)
        return sum(calls.values())

    def test_send_writes_delivery_first_then_sends(self):
        outcome = self.sender.send(
            {"bot_id": "bot-a", "chat_id": "chat-1", "kind": "text",
             "text": "xin chao"})
        self.assertEqual(outcome["status"], "sent")
        self.assertEqual(len(outcome["delivery_ids"]), 1)
        self.assertEqual(delivery.load_queue(self.root, "bot-a"), [])
        rows = delivery.read_send_log(self.root, "bot-a")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "sent")
        self.assertIsNotNone(rows[0]["message_id"])

    def test_long_text_chunked_same_group(self):
        fixture = json.loads(
            (FIXTURES / "zalo_emoji_heavy.json").read_text(encoding="utf-8"))
        text = fixture["message"]["text"]
        outcome = self.sender.send(
            {"bot_id": "bot-a", "chat_id": "chat-1", "kind": "text",
             "text": text})
        self.assertEqual(outcome["status"], "sent")
        self.assertGreater(len(outcome["delivery_ids"]), 1)
        sent = _control_get(self.server, "/__control/sent")["sent"]
        self.assertEqual(len(sent), len(outcome["delivery_ids"]))
        self.assertEqual("".join(s["text"] for s in sent), text)
        # Mọi chunk đều <= 2000 theo len() của máy chủ giả.
        for item in sent:
            self.assertLessEqual(len(item["text"]), 2000)

    def test_retryable_failure_stays_queued_then_retry_sends(self):
        _control_post(self.server, "/__control/script",
                      {"method": "sendMessage", "mode": "500", "count": 1})
        outcome = self.sender.send(
            {"bot_id": "bot-a", "chat_id": "chat-1", "kind": "text",
             "text": "tin can gui lai"})
        self.assertEqual(outcome["status"], "retry")
        queue = delivery.load_queue(self.root, "bot-a")
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0]["attempts"], 1)
        # Tới hạn retry -> gửi lại thành công.
        self.clock.now = queue[0]["next_retry_ts"] + 1
        retry = self.sender.send_queued(queue[0])
        self.assertEqual(retry["status"], "sent")
        self.assertEqual(delivery.load_queue(self.root, "bot-a"), [])

    def test_no_token_fallback(self):
        self.tokens.pop("bot-b")
        outcome = self.sender.send(
            {"bot_id": "bot-b", "chat_id": "chat-9", "kind": "text",
             "text": "xin chao"})
        self.assertEqual(outcome["status"], "no_token")
        # Không có lần gọi API nào (không thử token bot khác).
        self.assertEqual(self._calls(), 0)
        kinds = [a[0] for a in self.alerts]
        self.assertIn("token_missing", kinds)
        # bot-a vẫn gửi được bình thường.
        ok = self.sender.send(
            {"bot_id": "bot-a", "chat_id": "chat-1", "kind": "text",
             "text": "xin chao"})
        self.assertEqual(ok["status"], "sent")

    def test_send_log_checked_before_resend(self):
        entry = delivery.enqueue(
            self.root, "bot-a", "chat-1", "text", text="tin gia", now=NOW)
        delivery.append_send_log(
            self.root, "bot-a", entry["delivery_id"], "sent",
            message_id="fake-msg-99")
        before = self._calls()
        outcome = self.sender.send_queued(entry)
        self.assertEqual(outcome["status"], "already_sent")
        self.assertEqual(self._calls(), before)  # không gửi trùng
        self.assertEqual(delivery.load_queue(self.root, "bot-a"), [])

    def test_limiter_per_chat_gap(self):
        self.sender.send({"bot_id": "bot-a", "chat_id": "chat-1",
                          "kind": "text", "text": "mot"})
        self.sender.send({"bot_id": "bot-a", "chat_id": "chat-1",
                          "kind": "text", "text": "hai"})
        # Lần 2 phải chờ >= 1s (cùng chat).
        self.assertEqual(len(self.clock.sleeps), 1)
        self.assertGreaterEqual(self.clock.sleeps[0], 1.0)

    def test_limiter_burst_per_bot(self):
        for i in range(3):
            self.sender.send({"bot_id": "bot-a", "chat_id": "chat-%d" % i,
                              "kind": "text", "text": "tin %d" % i})
        self.assertEqual(self.clock.sleeps, [])
        self.sender.send({"bot_id": "bot-a", "chat_id": "chat-9",
                          "kind": "text", "text": "tin thu 4"})
        # Tin thứ 4 trong cùng 1 giây phải chờ (burst tối đa 3/giây).
        self.assertEqual(len(self.clock.sleeps), 1)
        self.assertGreater(self.clock.sleeps[0], 0)

    def test_429_backoff_and_quota_flag(self):
        _control_post(self.server, "/__control/script",
                      {"method": "sendMessage", "mode": "429", "count": 1})
        outcome = self.sender.send(
            {"bot_id": "bot-a", "chat_id": "chat-1", "kind": "text",
             "text": "xin chao"})
        self.assertEqual(outcome["status"], "retry")
        backoff = json.loads(
            (self.root / "delivery" / "bot-a" / "send_backoff.json").read_text(
                encoding="utf-8"))
        self.assertEqual(backoff["backoff_secs"], 60)
        self.assertTrue(backoff["quota_suspect"])
        kinds = [a[0] for a in self.alerts]
        self.assertIn("send_429", kinds)
        # Trong thời gian backoff: không gọi API nữa.
        before = self._calls()
        outcome2 = self.sender.send(
            {"bot_id": "bot-a", "chat_id": "chat-1", "kind": "text",
             "text": "tin khac"})
        self.assertEqual(outcome2["status"], "backoff")
        self.assertEqual(self._calls(), before)

    def test_429_backoff_doubles(self):
        _control_post(self.server, "/__control/script",
                      {"method": "sendMessage", "mode": "429", "count": 2})
        self.sender.send({"bot_id": "bot-a", "chat_id": "chat-1",
                          "kind": "text", "text": "mot"})
        self.clock.now += 61  # hết backoff 60s
        # Entry retry tới hạn nhưng backoff đã hết -> thử lại, lại 429.
        queue = delivery.load_queue(self.root, "bot-a")
        entry = dict(queue[0], next_retry_ts=self.clock.now)
        delivery.update_entry(self.root, "bot-a", entry)
        self.sender.send_queued(entry)
        backoff = json.loads(
            (self.root / "delivery" / "bot-a" / "send_backoff.json").read_text(
                encoding="utf-8"))
        self.assertEqual(backoff["backoff_secs"], 120)

    def test_photo_local_path_only_dead_no_api_call(self):
        before = self._calls()
        outcome = self.sender.send(
            {"bot_id": "bot-a", "chat_id": "chat-1", "kind": "photo",
             "local_path": "/duong/dan/anh.jpg"})
        self.assertEqual(outcome["status"], "dead")
        self.assertEqual(self._calls(), before)
        self.assertEqual(len(delivery.read_dead(self.root, "bot-a")), 1)

    def test_accounting_counters_updated(self):
        import accounting

        self.sender.send({"bot_id": "bot-a", "chat_id": "chat-1",
                          "kind": "text", "text": "xin chao"})
        counters = accounting.read_zalo_counters(self.root, "bot-a")
        self.assertEqual(counters["sent"], 1)
        _control_post(self.server, "/__control/script",
                      {"method": "sendMessage", "mode": "429", "count": 1})
        self.clock.now += 2
        self.sender.send({"bot_id": "bot-a", "chat_id": "chat-2",
                          "kind": "text", "text": "xin chao"})
        counters = accounting.read_zalo_counters(self.root, "bot-a")
        self.assertEqual(counters["count_429"], 1)


if __name__ == "__main__":
    unittest.main()
