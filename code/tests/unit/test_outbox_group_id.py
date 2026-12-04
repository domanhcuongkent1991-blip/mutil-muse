#!/usr/bin/env python3
"""Test group_id trên dòng outbox (v0.4, doc 09 §12 #16 / 04 §4).

Ngữ nghĩa: mọi chunk/phần của cùng 1 lần trả lời mang CÙNG 1 group_id
(chuỗi); mỗi lần trả lời riêng có group_id riêng; dòng cũ thiếu
group_id vẫn đọc được (nullable) và được tính là 1 nhóm riêng khi
đếm. Receiver trên PC KHÔNG sửa trong đợt này — test ở đây chứng
minh group_id đi qua receiver_main THẬT (HTTP + ghi file) nguyên vẹn
tới replies.jsonl. unittest, stdlib-only."""

import ipaddress
import json
import sys
import tempfile
import threading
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


class TestValidateGroupId(unittest.TestCase):
    def test_row_with_group_id_valid(self):
        row = _outbox_row(group_id="grp-1")
        self.assertEqual(reply_outbox.validate_outbox_row(row), [])

    def test_row_without_group_id_valid_nullable_old_row(self):
        row = _outbox_row()
        self.assertNotIn("group_id", row)
        self.assertEqual(reply_outbox.validate_outbox_row(row), [])

    def test_group_id_none_valid(self):
        row = _outbox_row(group_id=None)
        self.assertEqual(reply_outbox.validate_outbox_row(row), [])

    def test_group_id_non_string_invalid(self):
        self.assertTrue(
            reply_outbox.validate_outbox_row(_outbox_row(group_id=123)))
        self.assertTrue(
            reply_outbox.validate_outbox_row(_outbox_row(group_id=True)))

    def test_group_id_empty_string_validates_but_counts_as_ungrouped(self):
        # Kiểm tra ghi chấp nhận mọi chuỗi (kể cả rỗng); luật đếm
        # phòng thủ coi chuỗi rỗng như thiếu group_id.
        row = _outbox_row(group_id="")
        self.assertEqual(reply_outbox.validate_outbox_row(row), [])
        self.assertEqual(reply_outbox.count_sent_groups([row]), 1)
        self.assertEqual(reply_outbox.sent_group_key(row),
                         ("single", "d1"))


class TestAppendReadGroupId(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_group_id_roundtrip(self):
        reply_outbox.append_outbox(
            self.root, "bot-a", _outbox_row("d1", group_id="grp-1"))
        rows = reply_outbox.read_outbox_rows(self.root, "bot-a")
        self.assertEqual(rows[0]["group_id"], "grp-1")

    def test_old_row_without_field_reads_back_without_field(self):
        reply_outbox.append_outbox(self.root, "bot-a", _outbox_row("d1"))
        rows = reply_outbox.read_outbox_rows(self.root, "bot-a")
        self.assertNotIn("group_id", rows[0])
        self.assertIsNone(rows[0].get("group_id"))

    def test_group_id_none_roundtrip(self):
        reply_outbox.append_outbox(
            self.root, "bot-a", _outbox_row("d1", group_id=None))
        rows = reply_outbox.read_outbox_rows(self.root, "bot-a")
        self.assertIsNone(rows[0]["group_id"])


class FakeClock:
    def __init__(self, start=NOW):
        self.now = start

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class TestSenderGroupId(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="sender-groupid-")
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

    def test_three_chunks_share_one_group_id(self):
        text = "word " * 1000  # 5000 ký tự -> đúng 3 chunk Zalo.
        outcome = self.sender.send(
            {"bot_id": "bot-a", "chat_id": "chat-1", "kind": "text",
             "text": text, "event_key": "bot-a__ev1"})
        self.assertEqual(outcome["status"], "sent")
        rows = self._outbox_rows()
        self.assertEqual(len(rows), 3)
        self.assertEqual(len({r["reply_key"] for r in rows}), 3)
        self.assertEqual({r["group_id"] for r in rows},
                         {outcome["group_id"]})
        self.assertTrue(outcome["group_id"])
        self.assertEqual("".join(r["text_full"] for r in rows), text)
        # Sổ delivery ghi cùng group_id với outbox.
        log_groups = {r["group_id"] for r in
                      delivery.read_send_log(self.root, "bot-a")}
        self.assertEqual(log_groups, {outcome["group_id"]})

    def test_two_separate_sends_have_different_group_ids(self):
        first = self.sender.send(
            {"bot_id": "bot-a", "chat_id": "chat-1", "kind": "text",
             "text": "trả lời một", "event_key": "bot-a__ev1"})
        second = self.sender.send(
            {"bot_id": "bot-a", "chat_id": "chat-1", "kind": "text",
             "text": "trả lời hai", "event_key": "bot-a__ev2"})
        self.assertEqual(first["status"], "sent")
        self.assertEqual(second["status"], "sent")
        self.assertNotEqual(first["group_id"], second["group_id"])
        rows = self._outbox_rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["group_id"], first["group_id"])
        self.assertEqual(rows[1]["group_id"], second["group_id"])

    def test_explicit_group_id_shared_by_text_and_photo(self):
        # 1 lần trả lời chữ + ảnh do bên gọi cấp chung 1 group_id:
        # Sender tôn trọng group_id của lệnh gửi và mang sang outbox.
        shared = "grp-chu-va-anh-1"
        text_outcome = self.sender.send(
            {"bot_id": "bot-a", "chat_id": "chat-1", "kind": "text",
             "text": "đây là ảnh hoa đào", "group_id": shared,
             "event_key": "bot-a__ev1"})
        photo_outcome = self.sender.send(
            {"bot_id": "bot-a", "chat_id": "chat-1", "kind": "photo",
             "file_url": "https://example.invalid/hoa-dao.jpg",
             "caption": "ảnh hoa đào", "group_id": shared,
             "event_key": "bot-a__ev1"})
        self.assertEqual(text_outcome["status"], "sent")
        self.assertEqual(photo_outcome["status"], "sent")
        self.assertEqual(text_outcome["group_id"], shared)
        self.assertEqual(photo_outcome["group_id"], shared)
        rows = self._outbox_rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual({r["group_id"] for r in rows}, {shared})
        self.assertEqual({r["kind"] for r in rows}, {"text", "photo"})

    def test_dead_row_carries_group_id(self):
        self.tokens["bot-a"] = "TOKEN_SAI"
        outcome = self.sender.send(
            {"bot_id": "bot-a", "chat_id": "chat-1", "kind": "text",
             "text": "tin chết", "event_key": "bot-a__ev1"})
        self.assertEqual(outcome["status"], "dead")
        rows = self._outbox_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "dead")
        self.assertEqual(rows[0]["group_id"], outcome["group_id"])

    def test_retry_preserves_group_id(self):
        self._control_post("/__control/script",
                           {"method": "sendMessage", "mode": "500",
                            "count": 1})
        outcome = self.sender.send(
            {"bot_id": "bot-a", "chat_id": "chat-1", "kind": "text",
             "text": "tin cần gửi lại", "event_key": "bot-a__ev1"})
        self.assertEqual(outcome["status"], "retry")
        self.assertEqual(self._outbox_rows(), [])
        queue = delivery.load_queue(self.root, "bot-a")
        self.assertEqual(len(queue), 1)
        self.clock.now = queue[0]["next_retry_ts"] + 1
        retry = self.sender.send_queued(queue[0])
        self.assertEqual(retry["status"], "sent")
        rows = self._outbox_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["group_id"], outcome["group_id"])


class TestReceiverPassthrough(unittest.TestCase):
    """group_id đi qua syncer + receiver THẬT tới replies.jsonl."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="groupid-sync-")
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

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def replies_lines(self):
        path = self.pc_root / "data" / "bot-a" / "replies.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in
                path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_receiver_validation_accepts_group_id(self):
        # validate_reply_entry thật: trường lạ được giữ nguyên, dòng
        # mang group_id vẫn hợp lệ.
        row = _outbox_row("d1", group_id="grp-1")
        self.assertEqual(receiver.validate_reply_entry(row, "bot-a"), [])
        old_row = _outbox_row("d2")
        self.assertEqual(
            receiver.validate_reply_entry(old_row, "bot-a"), [])

    def test_group_id_survives_sync_to_replies_jsonl(self):
        reply_outbox.append_outbox(
            self.muse_root, "bot-a", _outbox_row("d1", group_id="grp-1"))
        reply_outbox.append_outbox(
            self.muse_root, "bot-a", _outbox_row("d2", group_id="grp-1"))
        reply_outbox.append_outbox(
            self.muse_root, "bot-a", _outbox_row("d3", group_id="grp-2"))
        reply_outbox.append_outbox(
            self.muse_root, "bot-a", _outbox_row("d4"))  # dòng cũ
        result = sync_replies.run_cycle(
            self.muse_root, log_fn=lambda msg: None,
            alert_fn=lambda k, b, d: None)
        self.assertFalse(result["skipped"])
        self.assertEqual(result["bots"]["bot-a"]["sent"], 4)
        rows = self.replies_lines()
        self.assertEqual([r["reply_key"] for r in rows],
                         ["d1", "d2", "d3", "d4"])
        self.assertEqual(rows[0]["group_id"], "grp-1")
        self.assertEqual(rows[1]["group_id"], "grp-1")
        self.assertEqual(rows[2]["group_id"], "grp-2")
        self.assertNotIn("group_id", rows[3])

    def test_select_batch_keeps_group_id_field(self):
        rows = [(1, _outbox_row("d1", group_id="grp-1")),
                (2, _outbox_row("d2", group_id="grp-1"))]
        batch = sync_replies.select_batch(rows)
        self.assertEqual([r["group_id"] for _n, r in batch],
                         ["grp-1", "grp-1"])


class TestCountSentGroups(unittest.TestCase):
    def test_three_chunks_one_group(self):
        rows = [_outbox_row("d%d" % i, group_id="grp-1")
                for i in (1, 2, 3)]
        self.assertEqual(reply_outbox.count_sent_groups(rows), 1)

    def test_two_separate_replies_two_groups(self):
        rows = [_outbox_row("d1", group_id="grp-1"),
                _outbox_row("d2", group_id="grp-2")]
        self.assertEqual(reply_outbox.count_sent_groups(rows), 2)

    def test_mixed_grouped_and_old_rows(self):
        rows = [_outbox_row("d1", group_id="grp-1"),
                _outbox_row("d2", group_id="grp-1"),
                _outbox_row("d3", group_id="grp-1"),
                _outbox_row("d4", group_id="grp-2"),
                _outbox_row("d5"),  # dòng cũ: 1 nhóm riêng
                _outbox_row("d6")]  # dòng cũ: 1 nhóm riêng
        self.assertEqual(reply_outbox.count_sent_groups(rows), 4)

    def test_only_sent_rows_count(self):
        rows = [_outbox_row("d1", group_id="grp-1", status="sent"),
                _outbox_row("d2", group_id="grp-1", status="dead"),
                _outbox_row("d3", group_id="grp-2", status="failed")]
        self.assertEqual(reply_outbox.count_sent_groups(rows), 1)
        self.assertEqual(
            reply_outbox.count_sent_groups(
                [_outbox_row("d1", status="dead")]), 0)

    def test_group_id_none_counts_as_own_group(self):
        rows = [_outbox_row("d1", group_id=None),
                _outbox_row("d2", group_id=None)]
        self.assertEqual(reply_outbox.count_sent_groups(rows), 2)

    def test_non_string_group_id_counts_as_own_group(self):
        rows = [_outbox_row("d1", group_id=123),
                _outbox_row("d2", group_id=123)]
        self.assertEqual(reply_outbox.count_sent_groups(rows), 2)

    def test_empty_and_non_dict_rows(self):
        self.assertEqual(reply_outbox.count_sent_groups([]), 0)
        self.assertEqual(
            reply_outbox.count_sent_groups(["chuỗi", None, 42]), 0)

    def test_sent_group_key_rules(self):
        self.assertIsNone(reply_outbox.sent_group_key(
            _outbox_row("d1", group_id="g", status="dead")))
        self.assertEqual(
            reply_outbox.sent_group_key(_outbox_row("d1", group_id="g")),
            ("group", "g"))
        self.assertEqual(
            reply_outbox.sent_group_key(_outbox_row("d1")),
            ("single", "d1"))
        row = _outbox_row("d1")
        del row["reply_key"]
        self.assertEqual(reply_outbox.sent_group_key(row, fallback=7),
                         ("single", 7))


if __name__ == "__main__":
    unittest.main()
