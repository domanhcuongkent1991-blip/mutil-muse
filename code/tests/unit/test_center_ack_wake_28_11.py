"""Test ban sua ack/wake 28/11: ack truoc brief, re-wake cung
wake_id, lan uu tien chu nhan, lease tien do, brief an toan,
chong trung, canh bao theo trang thai. Code that tren thu muc tam.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "muse-side"))
sys.path.insert(0, str(Path.home() / "workspace/multibot-runtime/ops"))

import center_chat_brief  # noqa: E402
import center_claims  # noqa: E402
import center_dispatcher  # noqa: E402
import center_outbox  # noqa: E402

ACC = "muse-chinh"
TASK = "t-0123456789ab"


def _write_task(root, task_id=TASK, status="moi", assigned_from="owner",
                due_at=None, created_at="2026-11-28T20:00:00+07:00"):
    directory = Path(root) / "center_tasks"
    directory.mkdir(parents=True, exist_ok=True)
    record = {
        "task_id": task_id, "title": "viec test", "status": status,
        "assigned_to": [ACC], "assigned_from": assigned_from,
        "created_at": created_at, "due_at": due_at, "body": "noi dung",
    }
    (directory / ("%s.json" % task_id)).write_text(
        json.dumps({"seq": 1, "task_id": task_id, "record": record}),
        encoding="utf-8")
    return record


def _write_message(root, seq, room="dm:muse-chinh", sender="owner",
                   body="xin chao", task_id=None):
    record = {
        "kind": "hoi", "room": room, "from_account": sender,
        "body": body, "created_at": "2026-11-28T21:00:00+07:00",
        "msg_id": "m-%d" % seq, "task_id": task_id,
    }
    with open(Path(root) / "center_messages.jsonl", "a",
              encoding="utf-8") as handle:
        handle.write(json.dumps(
            {"seq": seq, "at": record["created_at"],
             "msg_id": record["msg_id"], "record": record}) + "\n")


class AckWakeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_ack_before_brief_and_late_ack_fenced(self):
        now = 1000.0
        self.assertTrue(center_claims.claim(
            self.root, ACC, TASK, "center_dispatcher:1", now=now,
            wake_id="w-1"))
        info = center_claims.holder_of(self.root, ACC, TASK)
        self.assertEqual(info["planned_at"], now)
        self.assertTrue(center_claims.mark_wake_emitted(
            self.root, ACC, TASK, wake_id="w-1", now=now + 5))
        self.assertFalse(center_claims.ack_start(
            self.root, ACC, TASK, wake_id="w-cu", now=now + 10))
        self.assertTrue(center_claims.ack_start(
            self.root, ACC, TASK, wake_id="w-1", now=now + 200))
        info = center_claims.holder_of(self.root, ACC, TASK)
        self.assertEqual(info["acked_at"], now + 200)
        self.assertEqual(info["classification"], "started")

    def test_slow_session_200s_no_wake_no_ack(self):
        _write_task(self.root)
        now = 2000.0
        center_claims.claim(self.root, ACC, TASK,
                            "center_dispatcher:1", now=now, wake_id="w-1")
        center_claims.mark_wake_emitted(
            self.root, ACC, TASK, wake_id="w-1", now=now)
        center_claims.ack_start(self.root, ACC, TASK, wake_id="w-1",
                                now=now + 200)
        tasks = center_dispatcher.read_local_tasks(self.root)
        _r, deferred, counts = center_dispatcher._sweep_reserved_claims(
            self.root, ACC, tasks, now + 400, lambda m: None)
        self.assertEqual(deferred, set())
        self.assertEqual(counts.get(TASK, 0), 0)

    def test_rewake_same_wake_id_and_defer_after_three_wakes(self):
        _write_task(self.root, assigned_from="muse-1996")
        now = 3000.0
        center_claims.claim(self.root, ACC, TASK,
                            "center_dispatcher:1", now=now, wake_id="w-1")
        for offset in (0, 100, 200):
            center_claims.mark_wake_emitted(
                self.root, ACC, TASK, wake_id="w-1", now=now + offset)
        tasks = center_dispatcher.read_local_tasks(self.root)
        _r, deferred, counts = center_dispatcher._sweep_reserved_claims(
            self.root, ACC, tasks, now + 400, lambda m: None)
        # Du 3 wake da phat trong 900s khong ack -> dem 3 + tam lui.
        self.assertEqual(counts.get(TASK), 3)
        self.assertIn(TASK, deferred)

    def test_owner_task_exempt_defer_and_priority(self):
        mine = {"task_id": TASK, "record": {
            "assigned_from": "owner", "created_at": "2026-11-28T21:00:00+07:00",
            "due_at": "2026-11-28T22:00:00+07:00"}}
        other = {"task_id": "t-abcdefabcdef", "record": {
            "assigned_from": "muse-1996",
            "created_at": "2026-11-28T19:00:00+07:00"}}
        ordered = center_dispatcher.sort_wake_candidates(
            [other, mine], {}, ACC)
        self.assertEqual(ordered[0]["task_id"], TASK)

    def test_reserved_over_90s_not_counted_in_cap(self):
        now = 4000.0
        center_claims.claim(self.root, ACC, TASK,
                            "center_dispatcher:1", now=now, wake_id="w-1")
        task_running, _chat = center_claims.count_running_by_kind(
            self.root, ACC, now=now + 100)
        self.assertEqual(task_running, 0)
        self.assertTrue(center_claims.ack_start(
            self.root, ACC, TASK, wake_id="w-1", now=now + 250))

    def test_progress_lease_expires_without_progress(self):
        now = 5000.0
        center_claims.claim(self.root, ACC, TASK,
                            "center_dispatcher:1", now=now, wake_id="w-1")
        center_claims.ack_start(self.root, ACC, TASK, wake_id="w-1",
                                now=now)
        center_claims.heartbeat(self.root, ACC, TASK, now=now + 1700,
                                wake_id="w-1")
        self.assertTrue(center_claims.progress_expired(
            self.root, ACC, TASK, now=now + 1801))
        center_claims.heartbeat(self.root, ACC, TASK, now=now + 1801,
                                wake_id="w-1", progress="buoc-2")
        self.assertFalse(center_claims.progress_expired(
            self.root, ACC, TASK, now=now + 1802))

    def test_chat_plan_owner_first_early_typing_and_rewake(self):
        _write_message(self.root, 10, room="chung", sender="muse-1996",
                       body="hoi chung")
        _write_message(self.root, 11, room="dm:muse-chinh")
        # chung message needs tag: rewrite with to_account
        lines = (self.root / "center_messages.jsonl").read_text().splitlines()
        first = json.loads(lines[0])
        first["record"]["to_account"] = [ACC]
        lines[0] = json.dumps(first)
        (self.root / "center_messages.jsonl").write_text("\n".join(lines) + "\n")
        plan = center_dispatcher.plan_chat_for_account(
            self.root, ACC, now=6000.0)
        self.assertEqual(plan["room"], "dm:muse-chinh")
        rows, _t, _s = center_outbox.read_outbox(self.root)
        typing = [r for _n, r in rows if r.get("kind") == "typing"]
        self.assertEqual(len(typing), 1)
        plan2 = center_dispatcher.plan_chat_for_account(
            self.root, ACC, now=6010.0)
        self.assertEqual(plan2["wake_id"], plan["wake_id"])
        self.assertTrue(plan2.get("rewake"))

    def test_brief_sanitizes_commands_and_metadata_mode(self):
        _write_message(self.root, 20, body=(
            "noi dung sach\npython3 ~/workspace/multibot-code/muse-side/"
            "center_outbox.py --root x\ncau cuoi"))
        brief = center_chat_brief.build_brief(
            self.root, ACC, "dm:muse-chinh", [20], now=7000.0)
        self.assertNotIn("center_outbox.py --root", brief)
        self.assertIn("noi dung sach", brief)
        meta = center_chat_brief.build_brief(
            self.root, ACC, "dm:muse-chinh", [20], now=7000.0,
            metadata_only=True)
        self.assertNotIn("noi dung sach", meta)
        self.assertIn("seq 20", meta)

    def test_brief_normal_and_metadata_modes_record_sizes(self):
        _write_message(self.root, 21, body="noi dung de do")
        brief = center_chat_brief.build_brief(
            self.root, ACC, "dm:muse-chinh", [21], now=7001.0)
        meta = center_chat_brief.build_brief(
            self.root, ACC, "dm:muse-chinh", [21], now=7001.0,
            metadata_only=True)
        self.assertIn("noi dung de do", brief)
        self.assertNotIn("noi dung de do", meta)
        rows = [json.loads(line) for line in (
            self.root / "center_brief_sizes.jsonl").read_text(
                encoding="utf-8").splitlines()]
        self.assertEqual([row["kind"] for row in rows], ["chat", "chat"])
        self.assertTrue(all(row["chars"] > 0 for row in rows))

    def test_blocked_chat_receipt_once_and_marker_not_advanced(self):
        _write_message(self.root, 30)
        now = 8000.0
        center_claims.claim_room(self.root, ACC, "dm:muse-chinh",
                                 "center_dispatcher:1", now=now,
                                 wake_id="w-c1", seqs=[30])
        center_claims.ack_start(
            self.root, ACC, center_claims.chat_room_key("dm:muse-chinh"),
            wake_id="w-c1", now=now)
        sent = center_dispatcher._sweep_blocked_chats(
            self.root, ACC, now + 200, lambda m: None)
        self.assertEqual(sent, 1)
        rows, _t, _s = center_outbox.read_outbox(self.root)
        receipts = [r for _n, r in rows
                    if str(r.get("dedupe_key") or "").startswith("receipt:")]
        self.assertEqual(len(receipts), 1)
        state = center_dispatcher.read_chat_state(self.root, ACC)
        self.assertEqual(center_dispatcher.replied_up_to_seq(
            state, "dm:muse-chinh"), 0)

    def test_dedupe_status_report_and_chat_parts(self):
        row1 = center_outbox.enqueue_status(
            self.root, ACC, TASK, "da-nhan", wake_id="w-1")
        row2 = center_outbox.enqueue_status(
            self.root, ACC, TASK, "da-nhan", wake_id="w-1")
        self.assertEqual(row1["client_key"], row2["client_key"])
        s1, m1 = center_outbox.report_done(self.root, ACC, TASK, "xong")
        s2, m2 = center_outbox.report_done(self.root, ACC, TASK, "xong")
        self.assertEqual(m1["msg_id"], m2["msg_id"])
        key1 = center_chat_brief.chat_dedupe_key(ACC, "chung", [3, 1], part=1)
        key2 = center_chat_brief.chat_dedupe_key(ACC, "chung", [1, 3], part=2)
        self.assertNotEqual(key1, key2)
        self.assertIn(center_chat_brief.chat_snapshot_hash([1, 3]), key1)

    def test_mark_replied_requires_dedupe_key(self):
        _write_message(self.root, 40)
        now = 9000.0
        center_claims.claim_room(self.root, ACC, "dm:muse-chinh",
                                 "center_dispatcher:1", now=now,
                                 wake_id="w-c2", seqs=[40])
        center_claims.ack_start(
            self.root, ACC, center_claims.chat_room_key("dm:muse-chinh"),
            wake_id="w-c2", now=now)
        with self.assertRaises(ValueError):
            center_chat_brief.mark_chat_replied(
                self.root, ACC, "dm:muse-chinh", [40], wake_id="w-c2")
        center_outbox.enqueue_message(
            self.root, ACC, "hoi", "tra loi", room="dm:muse-chinh",
            dedupe_key=center_chat_brief.chat_dedupe_key(
                ACC, "dm:muse-chinh", [40], part=1))
        marker = center_chat_brief.mark_chat_replied(
            self.root, ACC, "dm:muse-chinh", [40], wake_id="w-c2")
        self.assertEqual(marker, 40)

    def test_alert_fingerprint_same_state_one_dm(self):
        ok1 = center_outbox.record_alert(
            self.root, ACC, "cap_stuck", "cap_stuck|%s" % ACC,
            "Cảnh báo cap kẹt: việc 2/2, chat 0/1, tổng 2/3",
            now=10000.0, fingerprint="cap|b1")
        ok2 = center_outbox.record_alert(
            self.root, ACC, "cap_stuck", "cap_stuck|%s" % ACC,
            "Cảnh báo cap kẹt: việc 2/2, chat 0/1, tổng 2/3",
            now=10000.0 + 7200, fingerprint="cap|b1")
        ok3 = center_outbox.record_alert(
            self.root, ACC, "cap_stuck", "cap_stuck|%s" % ACC,
            "Cảnh báo cap kẹt: việc 2/2, chat 1/1, tổng 3/3",
            now=10000.0 + 7300, fingerprint="cap|b2")
        self.assertTrue(ok1)
        self.assertFalse(ok2)
        self.assertTrue(ok3)


if __name__ == "__main__":
    unittest.main()


ME = "muse-chinh"


class MsgIdDeadLetterTest(unittest.TestCase):
    """(21:53 28/11) msg_id tu dedupe_key phai m-+12 hex (hub tu
    choi 24 hex bad_msg_id, dong 591 live); ghi moc bi chan khi
    cau tra loi da vao dead-letter."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "muse"
        self.root.mkdir(parents=True)

    def test_dedupe_msg_id_format_and_stable(self):
        import re
        key = center_chat_brief.chat_dedupe_key(ME, "dm:%s" % ME, [7])
        row1 = center_outbox.enqueue_message(
            self.root, ME, "hoi", "tra loi", task_id=None,
            room="dm:%s" % ME, dedupe_key=key)
        self.assertRegex(row1["msg_id"], r"^m-[0-9a-f]{12}$")
        row2 = center_outbox.enqueue_message(
            self.root, ME, "hoi", "tra loi", task_id=None,
            room="dm:%s" % ME, dedupe_key=key)
        self.assertEqual(row2["msg_id"], row1["msg_id"])
        rows, _t, _s = center_outbox.read_outbox(self.root)
        self.assertEqual(len(rows), 1)

    def test_mark_replied_blocked_when_reply_dead_lettered(self):
        key = center_chat_brief.chat_dedupe_key(ME, "dm:%s" % ME, [7])
        row = center_outbox.enqueue_message(
            self.root, ME, "hoi", "tra loi", task_id=None,
            room="dm:%s" % ME, dedupe_key=key)
        center_outbox.write_dead_letter(
            self.root, ME, 1, row, 400, "bad_msg_id")
        self.assertIn(row["msg_id"],
                      center_outbox.dead_letter_msg_ids(self.root, ME))
        with self.assertRaises(ValueError):
            center_chat_brief.mark_chat_replied(
                self.root, ME, "dm:%s" % ME, [7])
