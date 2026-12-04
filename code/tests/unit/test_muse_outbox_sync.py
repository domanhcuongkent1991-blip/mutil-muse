#!/usr/bin/env python3
"""Test đường đồng bộ trả lời GĐ3b phía Muse: outbox (ghi khi kết quả
cuối), Sender tích hợp (chỉ ghi khi sent/dead, không ghi khi retry),
syncer (cursor, đợt, thất bại, cảnh báo). unittest, stdlib-only."""

import ipaddress
import json
import stat
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "muse-side"))
sys.path.insert(0, str(REPO_ROOT / "simulators"))

import delivery  # noqa: E402
import reply_outbox  # noqa: E402
import sender as sender_mod  # noqa: E402
import sync_replies  # noqa: E402
try:
    from fake_zalo_server import FakeZaloServer  # noqa: E402
except ImportError:
    # Cay PC khong co simulators/ (pham vi khac) — bo qua co
    # ly do thay vi loi nap module (don test 04/12/2026).
    raise unittest.SkipTest(
        "thieu simulators/fake_zalo_server.py trong cay nay "
        "(pham vi PC khong co) — bo qua test may chu Zalo gia")
from pc.sync_receiver import receiver_main as receiver  # noqa: E402

TOKEN_A = "TEST_TOKEN_DUMMY_A"
NOW = 1793000000.0


def _outbox_row(reply_key="d1", bot_id="bot-a", status="sent", **overrides):
    row = {
        "reply_key": reply_key,
        "bot_id": bot_id,
        "chat_id": "chat-1",
        "chat_title": None,
        "in_reply_to_event_key": "bot-a__ev1",
        "sent_at": "2026-11-15T08:00:00+00:00",
        "status": status,
        "message_id": "m1",
        "kind": "text",
        "text_full": "trả lời đây",
        "caption": None,
        "retry_count": 0,
    }
    row.update(overrides)
    return row


class TestOutbox(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_append_and_read_roundtrip(self):
        reply_outbox.append_outbox(self.root, "bot-a", _outbox_row("d1"))
        reply_outbox.append_outbox(self.root, "bot-a", _outbox_row("d2"))
        rows, total, skipped = reply_outbox.read_outbox(self.root, "bot-a")
        self.assertEqual(total, 2)
        self.assertEqual(skipped, 0)
        self.assertEqual([(n, r["reply_key"]) for n, r in rows],
                         [(1, "d1"), (2, "d2")])
        path = reply_outbox.outbox_path(self.root, "bot-a")
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_read_missing_outbox_empty(self):
        rows, total, skipped = reply_outbox.read_outbox(self.root, "bot-a")
        self.assertEqual((rows, total, skipped), ([], 0, 0))
        self.assertEqual(reply_outbox.count_outbox(self.root, "bot-a"), 0)

    def test_append_invalid_raises(self):
        row = _outbox_row("d1")
        del row["reply_key"]
        with self.assertRaises(ValueError):
            reply_outbox.append_outbox(self.root, "bot-a", row)
        with self.assertRaises(ValueError):
            reply_outbox.append_outbox(self.root, "bot-a",
                                       _outbox_row("d1", status="lạ"))
        with self.assertRaises(ValueError):
            reply_outbox.append_outbox(self.root, "bot-a",
                                       _outbox_row("d1", bot_id="bot-b"))

    def test_validate_row(self):
        self.assertEqual(reply_outbox.validate_outbox_row(_outbox_row()), [])
        self.assertTrue(reply_outbox.validate_outbox_row("chuỗi"))
        row = _outbox_row(message_id=123)
        self.assertTrue(reply_outbox.validate_outbox_row(row))
        row = _outbox_row(retry_count=-1)
        self.assertTrue(reply_outbox.validate_outbox_row(row))
        row = _outbox_row(retry_count=None)
        self.assertEqual(reply_outbox.validate_outbox_row(row), [])

    def test_corrupt_line_skipped_but_line_numbers_stable(self):
        path = reply_outbox.outbox_path(self.root, "bot-a")
        path.write_text(
            json.dumps(_outbox_row("d1")) + "\n"
            + "dòng hỏng\n"
            + json.dumps(_outbox_row("d2")) + "\n",
            encoding="utf-8")
        rows, total, skipped = reply_outbox.read_outbox(self.root, "bot-a")
        self.assertEqual(total, 3)
        self.assertEqual(skipped, 1)
        self.assertEqual([(n, r["reply_key"]) for n, r in rows],
                         [(1, "d1"), (3, "d2")])

    def test_failed_status_accepted_for_compat(self):
        self.assertEqual(
            reply_outbox.validate_outbox_row(_outbox_row(status="failed")),
            [])


class FakeClock:
    def __init__(self, start=NOW):
        self.now = start

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class TestSenderOutboxIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="sender-outbox-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.server = FakeZaloServer(tokens=[TOKEN_A])
        self.server.start()
        self.addCleanup(self.server.stop)
        self.clock = FakeClock()
        self.tokens = {"bot-a": TOKEN_A}
        self.sender = sender_mod.Sender(
            self.root,
            token_provider=lambda bot_id: self.tokens.get(bot_id),
            base_url=self.server.base_url,
            now_fn=self.clock.time, sleep_fn=self.clock.sleep,
            log_fn=lambda msg: None,
            alert_fn=lambda k, b, d: None)

    def _control_post(self, path, obj):
        data = json.dumps(obj).encode("utf-8")
        req = urllib.request.Request(
            self.server.base_url + path, data=data,
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _outbox_rows(self):
        return reply_outbox.read_outbox_rows(self.root, "bot-a")

    def test_success_writes_one_sent_row(self):
        outcome = self.sender.send(
            {"bot_id": "bot-a", "chat_id": "chat-1", "kind": "text",
             "text": "xin chào", "event_key": "bot-a__ev9"})
        self.assertEqual(outcome["status"], "sent")
        rows = self._outbox_rows()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["status"], "sent")
        self.assertEqual(row["reply_key"], outcome["delivery_ids"][0])
        self.assertEqual(row["text_full"], "xin chào")
        self.assertEqual(row["in_reply_to_event_key"], "bot-a__ev9")
        self.assertEqual(row["chat_id"], "chat-1")
        self.assertIsInstance(row["message_id"], str)
        self.assertTrue(row["message_id"])

    def test_retry_writes_no_row_until_final_success(self):
        self._control_post("/__control/script",
                           {"method": "sendMessage", "mode": "500",
                            "count": 1})
        outcome = self.sender.send(
            {"bot_id": "bot-a", "chat_id": "chat-1", "kind": "text",
             "text": "tin cần gửi lại"})
        self.assertEqual(outcome["status"], "retry")
        self.assertEqual(self._outbox_rows(), [])
        queue = delivery.load_queue(self.root, "bot-a")
        self.assertEqual(len(queue), 1)
        self.clock.now = queue[0]["next_retry_ts"] + 1
        retry = self.sender.send_queued(queue[0])
        self.assertEqual(retry["status"], "sent")
        rows = self._outbox_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "sent")

    def test_permanent_failure_writes_one_dead_row(self):
        self._control_post("/__control/script",
                           {"method": "sendMessage", "mode": "403",
                            "count": 1})
        # 403 ở Zalo -> UNKNOWN (1 retry) rồi mới chết; ép chết bằng
        # cách gửi tới khi hết retry: dùng token sai -> 401 PERMANENT.
        self.tokens["bot-a"] = "TOKEN_SAI"
        outcome = self.sender.send(
            {"bot_id": "bot-a", "chat_id": "chat-1", "kind": "text",
             "text": "tin chết"})
        self.assertEqual(outcome["status"], "dead")
        rows = self._outbox_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "dead")
        self.assertEqual(rows[0]["text_full"], "tin chết")
        self.assertTrue(rows[0]["error_class"])

    def test_outbox_write_failure_does_not_break_send(self):
        # Làm outbox thành thư mục để ghi append lỗi -> lần gửi vẫn OK.
        path = reply_outbox.outbox_path(self.root, "bot-a")
        path.unlink(missing_ok=True)
        path.mkdir(parents=True, exist_ok=True)
        outcome = self.sender.send(
            {"bot_id": "bot-a", "chat_id": "chat-1", "kind": "text",
             "text": "vẫn gửi được"})
        self.assertEqual(outcome["status"], "sent")


class TestSelectBatch(unittest.TestCase):
    def test_max_lines(self):
        rows = [(i, _outbox_row("d%d" % i)) for i in range(1, 60)]
        batch = sync_replies.select_batch(rows)
        self.assertEqual(len(batch), 50)
        self.assertEqual(batch[0][0], 1)
        self.assertEqual(batch[-1][0], 50)

    def test_max_bytes(self):
        big = _outbox_row("d1", text_full="x" * 1000)
        rows = [(i, dict(big, reply_key="d%d" % i)) for i in range(1, 10)]
        batch = sync_replies.select_batch(rows, max_bytes=2500)
        self.assertLess(len(batch), 9)
        self.assertGreaterEqual(len(batch), 1)

    def test_single_oversized_row_still_selected(self):
        big = _outbox_row("d1", text_full="x" * 5000)
        batch = sync_replies.select_batch([(1, big)], max_bytes=100)
        self.assertEqual(len(batch), 1)

    def test_empty_rows_empty_batch(self):
        self.assertEqual(sync_replies.select_batch([]), [])


class TestLoadSyncConfigs(unittest.TestCase):
    def test_loads_valid_configs_skips_bad(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_dir = root / "sync-config"
            config_dir.mkdir()
            (config_dir / "bot-a.json").write_text(json.dumps({
                "endpoint": "http://127.0.0.1:8766/",
                "sync_secret": "SECRET_A", "via_proxy": False}))
            (config_dir / "bot-b.json").write_text(json.dumps({
                "endpoint": "http://127.0.0.1:8766",
                "secret": "SECRET_B"}))
            (config_dir / "Bad_ID.json").write_text(json.dumps({
                "endpoint": "http://x", "sync_secret": "S"}))
            (config_dir / "bot-c.json").write_text(json.dumps({
                "endpoint": "http://127.0.0.1:8766"}))
            (config_dir / "bot-d.json").write_text("không phải json")
            configs = sync_replies.load_sync_configs(root)
            self.assertEqual(set(configs), {"bot-a", "bot-b"})
            self.assertEqual(configs["bot-a"]["endpoint"],
                             "http://127.0.0.1:8766")
            self.assertEqual(configs["bot-a"]["secret"], "SECRET_A")
            self.assertFalse(configs["bot-a"]["via_proxy"])
            self.assertEqual(configs["bot-b"]["secret"], "SECRET_B")

    def test_missing_config_dir_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(sync_replies.load_sync_configs(Path(tmp)), {})


class SyncerFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="syncer-test-")
        self.addCleanup(self.tmp.cleanup)
        self.muse_root = Path(self.tmp.name) / "muse"
        self.pc_root = Path(self.tmp.name) / "pc"
        self.muse_root.mkdir()
        self.pc_root.mkdir()
        (self.pc_root / "secrets").mkdir()
        (self.pc_root / "registry.json").write_text(json.dumps(
            {"version": 1, "bots": {"bot-a": {"bot_id": "bot-a"}}}))
        (self.pc_root / "secrets" / "bot-a.sync_secret").write_text("SYNC_S\n")
        self.ctx = receiver.ReceiverContext(
            self.pc_root, [ipaddress.ip_network("127.0.0.0/8")],
            log_fn=lambda msg: None, min_gap=0)
        self.server = receiver.make_server(self.ctx, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": 0.02},
                                       daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        config_dir = self.muse_root / "sync-config"
        config_dir.mkdir()
        (config_dir / "bot-a.json").write_text(json.dumps({
            "endpoint": "http://127.0.0.1:%d" % self.port,
            "sync_secret": "SYNC_S", "via_proxy": False}))
        self.logs = []
        self.alerts = []

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def run_cycle(self):
        """Chạy 1 chu kỳ, trả stats của bot-a (hoặc dict chu kỳ nếu bị bỏ)."""
        result = sync_replies.run_cycle(
            self.muse_root, log_fn=self.logs.append,
            alert_fn=lambda k, b, d: self.alerts.append((k, b, d)))
        if result.get("skipped"):
            return result
        return result["bots"]["bot-a"]

    def replies_lines(self):
        path = self.pc_root / "data" / "bot-a" / "replies.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in
                path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def cursor(self):
        path = self.muse_root / "sync_cursors" / "bot-a.json"
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))


class TestSyncerCycle(SyncerFixture):
    def test_cycle_syncs_rows_and_advances_cursor(self):
        reply_outbox.append_outbox(self.muse_root, "bot-a",
                                   _outbox_row("d1"))
        reply_outbox.append_outbox(self.muse_root, "bot-a",
                                   _outbox_row("d2"))
        stats = self.run_cycle()
        self.assertEqual(stats["sent"], 2)
        self.assertIsNone(stats["error"])
        rows = self.replies_lines()
        self.assertEqual([r["reply_key"] for r in rows], ["d1", "d2"])
        cursor = self.cursor()
        self.assertEqual(cursor["line"], 2)
        self.assertEqual(cursor["reply_key"], "d2")

    def test_second_cycle_sends_nothing(self):
        reply_outbox.append_outbox(self.muse_root, "bot-a",
                                   _outbox_row("d1"))
        self.run_cycle()
        stats = self.run_cycle()
        self.assertEqual(stats["sent"], 0)
        self.assertEqual(len(self.replies_lines()), 1)

    def test_new_rows_after_first_cycle_sync_incrementally(self):
        reply_outbox.append_outbox(self.muse_root, "bot-a",
                                   _outbox_row("d1"))
        self.run_cycle()
        reply_outbox.append_outbox(self.muse_root, "bot-a",
                                   _outbox_row("d2"))
        stats = self.run_cycle()
        self.assertEqual(stats["sent"], 1)
        self.assertEqual([r["reply_key"] for r in self.replies_lines()],
                         ["d1", "d2"])

    def test_wrong_secret_cursor_does_not_advance(self):
        reply_outbox.append_outbox(self.muse_root, "bot-a",
                                   _outbox_row("d1"))
        (self.muse_root / "sync-config" / "bot-a.json").write_text(
            json.dumps({"endpoint": "http://127.0.0.1:%d" % self.port,
                        "sync_secret": "SAI", "via_proxy": False}))
        stats = self.run_cycle()
        self.assertIsNotNone(stats["error"])
        self.assertEqual(stats["sent"], 0)
        self.assertIsNone(self.cursor())
        self.assertEqual(self.replies_lines(), [])

    def test_receiver_down_cursor_does_not_advance(self):
        self._stop_server()
        reply_outbox.append_outbox(self.muse_root, "bot-a",
                                   _outbox_row("d1"))
        stats = self.run_cycle()
        self.assertIsNotNone(stats["error"])
        self.assertIsNone(self.cursor())

    def test_corrupt_outbox_line_cursor_advances_past_it(self):
        path = reply_outbox.outbox_path(self.muse_root, "bot-a")
        path.write_text(
            json.dumps(_outbox_row("d1")) + "\n"
            + "dòng hỏng\n"
            + json.dumps(_outbox_row("d2")) + "\n",
            encoding="utf-8")
        stats = self.run_cycle()
        self.assertEqual(stats["sent"], 2)
        cursor = self.cursor()
        self.assertEqual(cursor["line"], 3)
        self.assertEqual([r["reply_key"] for r in self.replies_lines()],
                         ["d1", "d2"])

    def test_backlog_drains_over_cycles_with_small_batches(self):
        for i in range(1, 8):
            reply_outbox.append_outbox(
                self.muse_root, "bot-a", _outbox_row("d%d" % i))
        # Ép đợt nhỏ bằng cách bọc select_batch (default arg của nó
        # bind lúc định nghĩa nên vá hằng số không có tác dụng).
        original = sync_replies.select_batch
        sync_replies.select_batch = lambda rows, **kw: original(
            rows, max_lines=3)
        try:
            self.run_cycle()
            self.assertEqual(len(self.replies_lines()), 3)
            self.run_cycle()
            self.assertEqual(len(self.replies_lines()), 6)
            self.run_cycle()
            self.assertEqual(len(self.replies_lines()), 7)
        finally:
            sync_replies.select_batch = original

    def test_three_consecutive_failures_alert_once(self):
        self._stop_server()
        reply_outbox.append_outbox(self.muse_root, "bot-a",
                                   _outbox_row("d1"))
        self.run_cycle()
        self.assertEqual(self.alerts, [])
        self.run_cycle()
        self.assertEqual(self.alerts, [])
        self.run_cycle()
        self.assertEqual(len(self.alerts), 1)
        self.assertEqual(self.alerts[0][1], "bot-a")
        # Lần 4: không báo lặp (đã báo cho chuỗi thất bại này).
        self.run_cycle()
        self.assertEqual(len(self.alerts), 1)

    def test_no_secret_in_logs(self):
        reply_outbox.append_outbox(self.muse_root, "bot-a",
                                   _outbox_row("d1"))
        self.run_cycle()
        blob = "\n".join(self.logs)
        self.assertNotIn("SYNC_S", blob)
        self.assertNotIn("trả lời đây", blob)

    def test_cycle_lock_prevents_parallel_cycles(self):
        # Chu kỳ thứ 2 trong lúc chu kỳ 1 giữ khóa -> bỏ qua, không lỗi.
        import sync_replies as sync_mod
        with sync_mod._cycle_lock(self.muse_root):
            result = sync_replies.run_cycle(
                self.muse_root, log_fn=self.logs.append,
                alert_fn=lambda k, b, d: self.alerts.append((k, b, d)))
        self.assertTrue(result["skipped"])
        self.assertEqual(result["bots"], {})


if __name__ == "__main__":
    unittest.main()
