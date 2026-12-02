#!/usr/bin/env python3
"""Test hồi quy 02/12/2026 (đợt C) — 2 điểm độ tin cậy làn bot.

Điểm 5 — Zalo 5xx xếp lại thành lỗi thử lại được:
``shared.zalo_errors.classify_code`` trước đây cho mọi mã ngoài
{408,401,403,429,410,400} rơi xuống UNKNOWN (gồm mọi 5xx), mà
``delivery.next_retry_delay`` cho UNKNOWN chỉ 1 lần thử lại 60s
rồi chết. Sau sửa: 500–599 -> RETRYABLE_NETWORK (lịch retry đầy
đủ 30s->2m->10m->1h->4h, tối đa 6 lần thử). Đường poll dùng chung
hàm phân loại nhưng chỉ rẽ nhánh theo TOKEN_INVALID/success/408
nên hành vi poll không đổi (chỉ nhãn lỗi ghi lại đổi).

Điểm 6 — Giữ thứ tự chunk làn bot:
vòng gửi nhóm chunk trong ``sender.send`` trước đây chỉ dừng nhóm
khi outcome là backoff; chunk đầu retry/dead thì chunk sau vẫn
gửi -> lộn thứ tự/cụt đầu. Sau sửa: dừng nhóm khi bất kỳ chunk
nào không gửi được (trừ already_sent — chunk đã tới từ lần thử
trước); retry-runner trong dispatcher bỏ qua entry nếu còn entry
cũ hơn cùng group_id đang chờ.

Chạy từ `multibot-code/`:
    python3 -m unittest tests.unit.test_center_tincay_02_12_c -v
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "muse-side"))

import delivery  # noqa: E402
import dispatcher  # noqa: E402
import sender as sender_mod  # noqa: E402
import zalo_send  # noqa: E402
from shared.errors import ErrorClass  # noqa: E402
from shared.zalo_errors import classify_code, classify_response  # noqa: E402

NOW = 1793000000.0
TOKEN = "TEST_TOKEN_DUMMY_C"


def _resp(http_status=None, body=None, error_code=None,
          transport_error=None):
    return {"http_status": http_status, "body": body,
            "error_code": error_code, "transport_error": transport_error}


class TestZalo5xxRetryable(unittest.TestCase):
    """Điểm 5: 5xx -> RETRYABLE_NETWORK ở cả 2 hướng, cả 2 kênh."""

    def test_5xx_codes_retryable_both_directions(self):
        for code in (500, 502, 503, 504, 599):
            for direction in ("send", "poll"):
                result = classify_code(code, direction=direction)
                self.assertEqual(
                    result.error_class, ErrorClass.RETRYABLE_NETWORK,
                    "code=%s direction=%s" % (code, direction))
                self.assertFalse(result.is_success)
                self.assertFalse(result.is_no_new_messages)

    def test_5xx_boundaries_and_string_code(self):
        # Ngoài khoảng 500–599 vẫn UNKNOWN như cũ.
        self.assertEqual(classify_code(499).error_class,
                         ErrorClass.UNKNOWN)
        self.assertEqual(classify_code(600).error_class,
                         ErrorClass.UNKNOWN)
        # Mã dạng chuỗi (body JSON) vẫn chuẩn hóa rồi phân loại.
        self.assertEqual(classify_code("503").error_class,
                         ErrorClass.RETRYABLE_NETWORK)

    def test_5xx_via_response_channels(self):
        # Kênh HTTP status (body không parse được).
        result = classify_response(_resp(503, None), direction="send")
        self.assertEqual(result.error_class,
                         ErrorClass.RETRYABLE_NETWORK)
        # Kênh body error_code thắng HTTP 200.
        result = classify_response(
            _resp(200, {"ok": False, "error_code": 500}, error_code=500),
            direction="send")
        self.assertEqual(result.error_class,
                         ErrorClass.RETRYABLE_NETWORK)
        self.assertTrue(result.signal.startswith("body:"))

    def test_5xx_gets_full_retry_ladder(self):
        error_class = classify_code(503, direction="send").error_class
        delays = [delivery.next_retry_delay(attempt, error_class)
                  for attempt in range(1, 7)]
        self.assertEqual(delays, [30, 120, 600, 3600, 14400, None])
        # Đối chứng: UNKNOWN (mã lạ ngoài 5xx) vẫn chết sau 1 retry.
        self.assertEqual(
            delivery.next_retry_delay(1, ErrorClass.UNKNOWN), 60)
        self.assertIsNone(
            delivery.next_retry_delay(2, ErrorClass.UNKNOWN))

    def test_5xx_mark_failed_retries_beyond_first(self):
        # Trước sửa: lần thất bại thứ 2 với 5xx (UNKNOWN) là chết.
        with tempfile.TemporaryDirectory(prefix="tincay-c-") as tmp:
            root = Path(tmp)
            entry = delivery.enqueue(
                root, "bot-a", "chat-1", "text", text="tin gia",
                now=NOW)
            error_class = classify_code(500, direction="send").error_class
            first = delivery.mark_failed(
                root, "bot-a", entry["delivery_id"], error_class, now=NOW)
            self.assertEqual(first["outcome"], "retry")
            self.assertEqual(first["delay"], 30)
            second = delivery.mark_failed(
                root, "bot-a", entry["delivery_id"], error_class,
                now=NOW + 31)
            self.assertEqual(second["outcome"], "retry")
            self.assertEqual(second["delay"], 120)
            self.assertEqual(delivery.read_dead(root, "bot-a"), [])

    def test_poll_5xx_is_not_token_invalid(self):
        # Poller chỉ rẽ nhánh đặc biệt theo TOKEN_INVALID (vào
        # WAIT_TOKEN sau đủ số lần liên tiếp); 5xx phải ở đường
        # backoff chung, không được thành TOKEN_INVALID.
        result = classify_response(_resp(502, None), direction="poll")
        self.assertEqual(result.error_class,
                         ErrorClass.RETRYABLE_NETWORK)
        self.assertNotEqual(result.error_class,
                            ErrorClass.TOKEN_INVALID)
        self.assertTrue(result.is_error)


class FakeClock:
    def __init__(self, start=NOW):
        self.now = start
        self.sleeps = []

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class ScriptedAdapter:
    """Adapter giả: mỗi lần send_message lấy 1 kết quả trong kịch
    bản; hết kịch bản thì thành công."""

    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def send_message(self, chat_id, text, reply_to_message_id=None,
                     thread_id=None):
        self.calls.append(text)
        if self.results:
            return self.results.pop(0)
        return zalo_send.SendResult(ok=True, message_id="fake-msg")

    def send_chat_action(self, chat_id, action="typing"):
        return zalo_send.SendResult(ok=True)


def _fail(error_class):
    return zalo_send.SendResult(ok=False, error_class=error_class)


class TestSenderChunkOrder(unittest.TestCase):
    """Điểm 6 (phía sender): chunk không gửi được thì dừng nhóm."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="tincay-c-")
        self.root = Path(self.tmp.name)
        self.clock = FakeClock()
        # 2500 ký tự -> 2 chunk Zalo (1900 + 600).
        self.text = "x" * 2500

    def tearDown(self):
        self.tmp.cleanup()

    def _make_sender(self, adapter):
        return sender_mod.Sender(
            self.root,
            token_provider=lambda bot_id: TOKEN,
            adapter_factory=lambda bot_id, token: adapter,
            now_fn=self.clock.time, sleep_fn=self.clock.sleep,
            log_fn=lambda msg: None,
            alert_fn=lambda k, b, d: None)

    def _send_long(self, sender):
        return sender.send(
            {"bot_id": "bot-a", "chat_id": "chat-1", "kind": "text",
             "text": self.text})

    def test_first_chunk_retry_stops_group(self):
        adapter = ScriptedAdapter([_fail(ErrorClass.RETRYABLE_NETWORK)])
        outcome = self._send_long(self._make_sender(adapter))
        self.assertEqual(len(outcome["delivery_ids"]), 2)
        # Chunk 2 KHÔNG được thử gửi khi chunk 1 đang chờ retry.
        self.assertEqual(len(adapter.calls), 1)
        self.assertEqual(len(outcome["outcomes"]), 1)
        self.assertEqual(outcome["outcomes"][0]["status"], "retry")
        self.assertEqual(outcome["status"], "retry")
        queue = delivery.load_queue(self.root, "bot-a")
        self.assertEqual(len(queue), 2)
        self.assertEqual(queue[0]["attempts"], 1)
        self.assertEqual(queue[1]["attempts"], 0)

    def test_first_chunk_dead_stops_group(self):
        adapter = ScriptedAdapter([_fail(ErrorClass.PERMANENT)])
        outcome = self._send_long(self._make_sender(adapter))
        self.assertEqual(len(adapter.calls), 1)
        self.assertEqual(len(outcome["outcomes"]), 1)
        self.assertEqual(outcome["outcomes"][0]["status"], "dead")
        self.assertEqual(outcome["status"], "dead")
        # Chunk 1 vào thư chết; chunk 2 ở lại queue, chưa thử lần nào.
        self.assertEqual(len(delivery.read_dead(self.root, "bot-a")), 1)
        queue = delivery.load_queue(self.root, "bot-a")
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0]["attempts"], 0)

    def test_locked_first_chunk_stops_group(self):
        adapter = ScriptedAdapter([])
        sender = self._make_sender(adapter)
        with mock.patch.object(
                delivery, "acquire_send_lock", return_value=False):
            outcome = self._send_long(sender)
        # Khóa đang bị tiến trình khác giữ: không gọi API, không
        # gửi vượt chunk sau.
        self.assertEqual(adapter.calls, [])
        self.assertEqual(len(outcome["outcomes"]), 1)
        self.assertEqual(outcome["outcomes"][0]["status"], "locked")
        queue = delivery.load_queue(self.root, "bot-a")
        self.assertEqual(len(queue), 2)
        self.assertEqual([e["attempts"] for e in queue], [0, 0])

    def test_second_chunk_failure_after_first_sent(self):
        adapter = ScriptedAdapter([
            zalo_send.SendResult(ok=True, message_id="m1"),
            _fail(ErrorClass.RETRYABLE_NETWORK),
        ])
        outcome = self._send_long(self._make_sender(adapter))
        self.assertEqual(len(adapter.calls), 2)
        self.assertEqual(outcome["status"], "partial")
        queue = delivery.load_queue(self.root, "bot-a")
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0]["attempts"], 1)

    def test_all_chunks_sent_still_works(self):
        adapter = ScriptedAdapter([])
        outcome = self._send_long(self._make_sender(adapter))
        self.assertEqual(outcome["status"], "sent")
        self.assertEqual(len(adapter.calls), 2)
        self.assertEqual("".join(adapter.calls), self.text)
        self.assertEqual(delivery.load_queue(self.root, "bot-a"), [])


class FakeRetrySender:
    """Sender giả cho retry-runner: hành vi theo delivery_id, ghi
    kết quả vào delivery thật như Sender thật (sent -> mark_sent,
    retry/dead -> mark_failed)."""

    def __init__(self, root, behavior, now=NOW):
        self.root = root
        self.behavior = behavior  # delivery_id -> "sent"|"retry"|"dead"
        self.now = now
        self.calls = []

    def send_queued(self, entry):
        delivery_id = entry["delivery_id"]
        self.calls.append(delivery_id)
        status = self.behavior.get(delivery_id, "sent")
        if status == "sent":
            delivery.mark_sent(
                self.root, entry["bot_id"], delivery_id,
                message_id="fake-msg", now=self.now)
            return {"status": "sent", "delivery_id": delivery_id}
        error_class = (ErrorClass.RETRYABLE_NETWORK
                       if status == "retry" else ErrorClass.PERMANENT)
        delivery.mark_failed(
            self.root, entry["bot_id"], delivery_id, error_class,
            now=self.now)
        return {"status": status, "delivery_id": delivery_id}


class TestDispatcherRetryOrder(unittest.TestCase):
    """Điểm 6 (phía dispatcher): retry-runner giữ thứ tự group."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="tincay-c-")
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _enqueue(self, group_id, text, due=True):
        # Cùng created_ts như chunk thật của 1 lần gửi: thứ tự dựa
        # vào vị trí trong queue, không dựa vào mốc thời gian.
        entry = delivery.enqueue(
            self.root, "bot-a", "chat-1", "text", text=text,
            group_id=group_id, now=NOW)
        delivery.update_entry(self.root, "bot-a", dict(
            entry, next_retry_ts=NOW - 10 if due else NOW + 3600))
        return entry

    def _run_retries(self, sender):
        return dispatcher._run_retries(
            self.root, ["bot-a"], sender, NOW, lambda msg: None)

    def test_younger_skipped_while_older_pending_not_due(self):
        group = delivery.new_group_id()
        self._enqueue(group, "chunk 1", due=False)
        self._enqueue(group, "chunk 2", due=True)
        sender = FakeRetrySender(self.root, {})
        attempted = self._run_retries(sender)
        self.assertEqual(attempted, 0)
        self.assertEqual(sender.calls, [])

    def test_younger_skipped_when_older_fails_retry_same_pass(self):
        group = delivery.new_group_id()
        older = self._enqueue(group, "chunk 1", due=True)
        self._enqueue(group, "chunk 2", due=True)
        sender = FakeRetrySender(
            self.root, {older["delivery_id"]: "retry"})
        attempted = self._run_retries(sender)
        self.assertEqual(attempted, 1)
        self.assertEqual(sender.calls, [older["delivery_id"]])
        queue = delivery.load_queue(self.root, "bot-a")
        self.assertEqual(len(queue), 2)

    def test_chunks_sent_in_order_when_older_succeeds(self):
        group = delivery.new_group_id()
        older = self._enqueue(group, "chunk 1", due=True)
        younger = self._enqueue(group, "chunk 2", due=True)
        sender = FakeRetrySender(self.root, {})
        attempted = self._run_retries(sender)
        self.assertEqual(attempted, 2)
        self.assertEqual(
            sender.calls,
            [older["delivery_id"], younger["delivery_id"]])
        self.assertEqual(delivery.load_queue(self.root, "bot-a"), [])

    def test_different_group_not_blocked(self):
        self._enqueue(delivery.new_group_id(), "nhom khac", due=False)
        younger = self._enqueue(
            delivery.new_group_id(), "chunk le", due=True)
        sender = FakeRetrySender(self.root, {})
        attempted = self._run_retries(sender)
        self.assertEqual(attempted, 1)
        self.assertEqual(sender.calls, [younger["delivery_id"]])

    def test_younger_proceeds_after_older_dead(self):
        # Chunk cũ chết hẳn (rời queue) thì không còn "đang chờ":
        # chunk sau được gửi tiếp thay vì kẹt vĩnh viễn trong queue.
        group = delivery.new_group_id()
        older = self._enqueue(group, "chunk 1", due=True)
        younger = self._enqueue(group, "chunk 2", due=True)
        sender = FakeRetrySender(
            self.root, {older["delivery_id"]: "dead"})
        attempted = self._run_retries(sender)
        self.assertEqual(attempted, 2)
        self.assertEqual(
            sender.calls,
            [older["delivery_id"], younger["delivery_id"]])
        self.assertEqual(len(delivery.read_dead(self.root, "bot-a")), 1)


if __name__ == "__main__":
    unittest.main()
