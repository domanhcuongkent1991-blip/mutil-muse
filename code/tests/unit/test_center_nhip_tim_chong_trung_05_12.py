#!/usr/bin/env python3
"""Test nhip tim ben + chong tra loi trung (05/12/2026).

Pham vi 1 — nhip tim ben qua khoi dong lai: ghi boot/plan_done/poll,
do may len -> plan_done dau, khoang trong boot truoc, canh bao khi
nhip tim qua cu (qua duong record_alert chung).

Pham vi 2 — chong tra loi trung theo snapshot (tai hien su co
21:42/21:45 ngay 04/12/2026): hai duong gui cung snapshot, duong
gui tay khong kiem tra moc da tra loi 4719; sau sua chi mot tin
duoc ghi, khoa chuan sinh tu snapshot, flush bo dong trung cu.

unittest, stdlib-only, du lieu gia, khong secret that, khong mang.
"""

import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "muse-side"))
sys.path.insert(0, str(REPO_ROOT))

import center_claims  # noqa: E402
import center_heartbeat  # noqa: E402
import center_outbox  # noqa: E402
import center_overdue  # noqa: E402

ME = "muse-chinh"
ROOM = "dm:%s" % ME


def _write_chat_state(root, marker, room=ROOM, handled=None):
    path = Path(root) / "center_chat_state" / ("%s.json" % ME)
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {"replied_up_to_seq": marker}
    if handled is not None:
        entry["handled_seqs"] = handled
    path.write_text(json.dumps(
        {"account_id": ME, "rooms": {room: entry},
         "discussion_rounds": {}}, ensure_ascii=False), encoding="utf-8")


class HeartbeatTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_boot_plan_poll_survive_restart(self):
        t0 = 1_700_000_000.0
        center_heartbeat.record_boot(self.root, ME, "boot-a", now=t0)
        center_heartbeat.record_plan_done(
            self.root, ME, now=t0 + 30, boot_id="boot-a")
        center_heartbeat.record_poll_ok(
            self.root, ME, now=t0 + 45, boot_id="boot-a")
        center_heartbeat.record_plan_done(
            self.root, ME, now=t0 + 600, boot_id="boot-a")
        state = center_heartbeat.read_heartbeat(self.root, ME)
        self.assertEqual(state["boot_id"], "boot-a")
        self.assertEqual(state["first_plan_done_at"], t0 + 30)
        self.assertEqual(state["last_plan_done_at"], t0 + 600)
        durations = center_heartbeat.boot_durations(state)
        self.assertEqual(
            durations["boot_to_first_plan_done_seconds"], 30)
        self.assertEqual(
            durations["boot_to_first_poll_ok_seconds"], 45)

    def test_new_boot_keeps_previous_gap(self):
        t0 = 1_700_000_000.0
        center_heartbeat.record_plan_done(
            self.root, ME, now=t0, boot_id="boot-a")
        transition = center_heartbeat.record_boot(
            self.root, ME, "boot-b", now=t0 + 3600)
        self.assertIsNotNone(transition)
        self.assertEqual(transition["gap_seconds"], 3600)
        state = center_heartbeat.read_heartbeat(self.root, ME)
        self.assertEqual(state["boot_id"], "boot-b")
        self.assertEqual(
            state["previous_boot_last_plan_done_at"], t0)
        self.assertIsNone(state["first_plan_done_at"])
        # plan_done dau cua boot moi do duoc tu moc boot moi.
        center_heartbeat.record_plan_done(
            self.root, ME, now=t0 + 3690, boot_id="boot-b")
        durations = center_heartbeat.boot_durations(
            center_heartbeat.read_heartbeat(self.root, ME))
        self.assertEqual(
            durations["boot_to_first_plan_done_seconds"], 90)

    def test_stale_check_threshold(self):
        t0 = 1_700_000_000.0
        self.assertIsNone(center_heartbeat.stale_check(
            self.root, ME, now=t0))
        center_heartbeat.record_plan_done(
            self.root, ME, now=t0, boot_id="boot-a")
        self.assertIsNone(center_heartbeat.stale_check(
            self.root, ME, now=t0 + 300))
        stale = center_heartbeat.stale_check(
            self.root, ME, now=t0 + 3600)
        self.assertIsNotNone(stale)
        self.assertEqual(stale["age_seconds"], 3600)

    def test_overdue_scan_alerts_stale_heartbeat(self):
        t0 = 1_700_000_000.0
        center_heartbeat.record_plan_done(
            self.root, ME, now=t0, boot_id="boot-a")
        summary = center_overdue.scan(
            self.root, account_id=ME, now=t0 + 3600,
            notify_fn=lambda info: None,
            log_fn=lambda msg: None,
            alert_fn=lambda *a: None)
        self.assertEqual(summary["heartbeat_stale"], 1)
        alerts = list((self.root).rglob("*alert*"))
        found = False
        for path in alerts:
            if path.is_file() and "heartbeat_stale" in path.read_text(
                    encoding="utf-8", errors="ignore"):
                found = True
        self.assertTrue(found, "khong thay alert heartbeat_stale")

    def test_concurrent_writers_keep_state(self):
        t0 = 1_700_000_000.0

        def writer(offset):
            for i in range(20):
                center_heartbeat.record_plan_done(
                    self.root, ME, now=t0 + offset + i, boot_id="boot-a")

        threads = [threading.Thread(target=writer, args=(n * 1000,))
                   for n in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
            self.assertFalse(thread.is_alive())
        state = center_heartbeat.read_heartbeat(self.root, ME)
        self.assertEqual(state["boot_id"], "boot-a")
        self.assertIsNotNone(state["last_plan_done_at"])


class SnapshotGuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        _write_chat_state(self.root, marker=4700)

    def tearDown(self):
        self.tmp.cleanup()

    def _rows(self):
        rows, _total, _skipped = center_outbox.read_outbox(self.root)
        return [row for _n, row in rows]

    def test_canonical_key_from_snapshot(self):
        row = center_outbox.enqueue_message(
            self.root, ME, "hoi", "Tra loi", room=ROOM,
            snapshot_seqs=[4719])
        self.assertEqual(
            row["dedupe_key"],
            center_outbox.snapshot_dedupe_key(ME, ROOM, [4719]))
        self.assertEqual(row["snapshot_seqs"], [4719])

    def test_second_path_same_snapshot_returns_existing(self):
        first = center_outbox.enqueue_message(
            self.root, ME, "hoi", "Duong worker", room=ROOM,
            snapshot_seqs=[4719])
        second = center_outbox.enqueue_message(
            self.root, ME, "hoi", "Duong gui tay", room=ROOM,
            snapshot_seqs=[4719])
        self.assertEqual(first["msg_id"], second["msg_id"])
        self.assertEqual(len(self._rows()), 1)

    def test_manual_path_blocked_after_marker_4719(self):
        # Tai hien 21:42/21:45: moc da tra loi 4719 da ghi, duong
        # gui tay van gui lai cung snapshot -> bi chan.
        _write_chat_state(self.root, marker=4719)
        with self.assertRaises(ValueError):
            center_outbox.enqueue_message(
                self.root, ME, "hoi", "Gui tay trung", room=ROOM,
                snapshot_seqs=[4719])
        self.assertEqual(len(self._rows()), 0)

    def test_other_wake_blocked_by_claim(self):
        center_claims.claim_room(
            self.root, ME, ROOM, "worker", wake_id="wake-owner",
            seqs=[4719])
        with self.assertRaises(ValueError):
            center_outbox.enqueue_message(
                self.root, ME, "hoi", "Luot khac", room=ROOM,
                snapshot_seqs=[4719], wake_id="wake-other")
        row = center_outbox.enqueue_message(
            self.root, ME, "hoi", "Luot so huu", room=ROOM,
            snapshot_seqs=[4719], wake_id="wake-owner")
        self.assertEqual(row["body"], "Luot so huu")

    def test_multipart_reply_appends_parts(self):
        center_outbox.enqueue_message(
            self.root, ME, "hoi", "Phan 1", room=ROOM,
            snapshot_seqs=[4719], snapshot_part=1)
        center_outbox.enqueue_message(
            self.root, ME, "hoi", "Phan 2", room=ROOM,
            snapshot_seqs=[4719], snapshot_part=2)
        self.assertEqual(len(self._rows()), 2)

    def test_receipt_keeps_own_key_but_checks_marker(self):
        row = center_outbox.enqueue_message(
            self.root, ME, "hoi", "Bien nhan", room=ROOM,
            dedupe_key="receipt:%s:%s:abc" % (ME, ROOM),
            snapshot_seqs=[4719])
        self.assertTrue(row["dedupe_key"].startswith("receipt:"))
        _write_chat_state(self.root, marker=4719)
        with self.assertRaises(ValueError):
            center_outbox.enqueue_message(
                self.root, ME, "hoi", "Bien nhan 2", room=ROOM,
                dedupe_key="receipt:%s:%s:def" % (ME, ROOM),
                snapshot_seqs=[4719])

    def test_two_threads_one_snapshot_one_row(self):
        results = []
        errors = []

        def sender(body):
            try:
                results.append(center_outbox.enqueue_message(
                    self.root, ME, "hoi", body, room=ROOM,
                    snapshot_seqs=[4719]))
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=sender, args=("A",)),
                   threading.Thread(target=sender, args=("B",))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
            self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(len(self._rows()), 1)

    def test_flush_drops_legacy_duplicate_snapshot(self):
        key = center_outbox.snapshot_dedupe_key(ME, ROOM, [4719])
        center_outbox.enqueue_message(
            self.root, ME, "hoi", "Ban dau", room=ROOM,
            snapshot_seqs=[4719])
        # Dong trung kieu cu: ghi thang vao outbox, msg_id khac.
        legacy = {
            "kind": "hoi", "account_id": ME,
            "msg_id": "m-legacy000001", "to_account": None,
            "task_id": None, "body": "Ban trung cu", "file_id": None,
            "room": ROOM, "created_at": "2026-12-04T21:45:00+07:00",
            "dedupe_key": key,
        }
        with open(center_outbox.outbox_path(self.root), "a",
                  encoding="utf-8") as handle:
            handle.write(json.dumps(legacy) + "\n")
        config = {"account_id": ME,
                  "receiver_endpoint": "http://127.0.0.1:9/x",
                  "push_secret": "gia"}
        sent = []

        def fake_post(*args, **kwargs):
            sent.append(args)
            return 200, {"ok": True}, None

        first = center_outbox.flush(
            self.root, account_id=ME, config=config,
            log_fn=lambda msg: None, http_post_fn=fake_post)
        self.assertEqual(first["sent"], 1)
        second = center_outbox.flush(
            self.root, account_id=ME, config=config,
            log_fn=lambda msg: None, http_post_fn=fake_post)
        self.assertEqual(second["dropped"], 1)
        self.assertEqual(second["sent"], 0)


if __name__ == "__main__":
    unittest.main()
