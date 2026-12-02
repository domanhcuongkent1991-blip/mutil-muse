"""Test do tin cay 02/12 (diem 2 + diem 3): khoa claim nguyen tu,
wake_id duy nhat, cap theo planned_at, tran rewake duong chat."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "muse-side"))
sys.path.insert(0, str(Path.home() / "workspace/multibot-runtime/ops"))

import center_claims  # noqa: E402
import center_dispatcher  # noqa: E402

ACC = "muse-chinh"
TASK = "t-0123456789ab"


def _run_threads(testcase, functions):
    barrier = threading.Barrier(len(functions))
    errors = []

    def run(fn):
        try:
            barrier.wait(timeout=5)
            fn()
        except BaseException as exc:  # noqa: BLE001 - bao loi cua thread
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(fn,))
               for fn in functions]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    testcase.assertFalse(any(thread.is_alive() for thread in threads),
                         "thread claim bi treo")
    testcase.assertEqual(errors, [])


class ClaimAtomicityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_expired_takeover_multithread_only_one_winner(self):
        now = 10000.0
        self.assertTrue(center_claims.claim(
            self.root, ACC, TASK, "old", now=now - 2000,
            wake_id="w-old"))
        claim_path = center_claims.claim_path(self.root, ACC, TASK)
        os.utime(claim_path, (now - 2000, now - 2000))

        results = {}

        def make_worker(index):
            def worker():
                results[index] = center_claims.claim(
                    self.root, ACC, TASK, "h%d" % index, now=now,
                    wake_id="w%d" % index)
            return worker

        _run_threads(self, [make_worker(i) for i in range(12)])
        winners = [index for index, ok in results.items() if ok]
        self.assertEqual(len(winners), 1)
        info = center_claims.holder_of(self.root, ACC, TASK)
        self.assertEqual(info["holder"], "h%d" % winners[0])
        self.assertEqual(info["wake_id"], "w%d" % winners[0])

    def test_concurrent_mark_wake_emitted_keeps_all_attempts(self):
        self.assertTrue(center_claims.claim(
            self.root, ACC, TASK, "h", now=1000.0, wake_id="w1"))
        results = {}

        def make_worker(index):
            def worker():
                results[index] = center_claims.mark_wake_emitted(
                    self.root, ACC, TASK, wake_id="w1",
                    now=1000.0 + index)
            return worker

        _run_threads(self, [make_worker(i) for i in range(8)])
        self.assertTrue(all(results.values()))
        info = center_claims.holder_of(self.root, ACC, TASK)
        self.assertEqual(sorted(info["wake_attempts"]),
                         [1000.0 + i for i in range(8)])
        self.assertIn(info["wake_emitted_at"], info["wake_attempts"])

    def test_concurrent_ack_start_single_running_claim(self):
        self.assertTrue(center_claims.claim(
            self.root, ACC, TASK, "h", now=1000.0, wake_id="w1"))
        results = {}

        def make_worker(index):
            def worker():
                results[index] = center_claims.ack_start(
                    self.root, ACC, TASK, wake_id="w1",
                    now=1000.0 + index)
            return worker

        _run_threads(self, [make_worker(i) for i in range(6)])
        self.assertTrue(all(results.values()))
        self.assertEqual(center_claims.claim_phase(self.root, ACC, TASK),
                         center_claims.PHASE_RUNNING)
        self.assertTrue(center_claims.heartbeat_path(
            self.root, ACC, TASK).exists())
        info = center_claims.holder_of(self.root, ACC, TASK)
        self.assertIn(info["acked_at"], [1000.0 + i for i in range(6)])


class CapPlannedAtTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_reserved_cap_uses_planned_at_after_claim_rewrite(self):
        self.assertTrue(center_claims.claim(
            self.root, ACC, TASK, "h", now=1000.0, wake_id="w1"))
        # mark_wake_emitted ghi lai file claim va dua mtime len 1200;
        # tuoi reserved van phai tinh tu planned_at=1000.
        self.assertTrue(center_claims.mark_wake_emitted(
            self.root, ACC, TASK, wake_id="w1", now=1200.0))
        info = center_claims.list_claims(
            self.root, account_id=ACC, now=1200.0)[0]
        self.assertEqual(info["claim_age"], 0.0)
        self.assertEqual(info["reserved_age"], 200.0)
        self.assertEqual(center_claims.count_running(
            self.root, ACC, now=1200.0), 0)

    def test_reserved_cap_uses_planned_at_when_mtime_is_old(self):
        self.assertTrue(center_claims.claim(
            self.root, ACC, TASK, "h", now=1000.0, wake_id="w1"))
        claim_path = center_claims.claim_path(self.root, ACC, TASK)
        os.utime(claim_path, (500.0, 500.0))
        info = center_claims.list_claims(
            self.root, account_id=ACC, now=1010.0)[0]
        self.assertEqual(info["claim_age"], 510.0)
        self.assertEqual(info["reserved_age"], 10.0)
        self.assertEqual(center_claims.count_running(
            self.root, ACC, now=1010.0), 1)


class WakeIdUniqueTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _write_message(self, seq, room, sender, to_account=None):
        record = {
            "kind": "hoi", "room": room, "from_account": sender,
            "body": "xin chao", "created_at": "2026-12-02T08:00:00+07:00",
            "msg_id": "m-%d" % seq, "task_id": None,
        }
        if to_account is not None:
            record["to_account"] = to_account
        with open(self.root / "center_messages.jsonl", "a",
                  encoding="utf-8") as handle:
            handle.write(json.dumps(
                {"seq": seq, "at": record["created_at"],
                 "msg_id": record["msg_id"], "record": record}) + "\n")

    def test_chat_wake_id_unique_when_reclaimed_same_second(self):
        self._write_message(1, "dm:%s" % ACC, "owner")
        plan1 = center_dispatcher.plan_chat_for_account(
            self.root, ACC, now=1000.0)
        self.assertIsNotNone(plan1)
        self.assertTrue(center_claims.release_room(
            self.root, ACC, "dm:%s" % ACC, wake_id=plan1["wake_id"]))
        plan2 = center_dispatcher.plan_chat_for_account(
            self.root, ACC, now=1000.0)
        self.assertIsNotNone(plan2)
        self.assertNotEqual(plan1["wake_id"], plan2["wake_id"])
        self.assertTrue(plan2["wake_id"].startswith(
            "w-chat-dm-%s-1000000-" % ACC))

    def test_unique_wake_id_helper_same_now(self):
        first = center_dispatcher._unique_wake_id("w-test", 1000.0)
        second = center_dispatcher._unique_wake_id("w-test", 1000.0)
        self.assertNotEqual(first, second)


class ChatRewakeCapTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _write_message(self, seq, room, sender, to_account=None):
        record = {
            "kind": "hoi", "room": room, "from_account": sender,
            "body": "xin chao", "created_at": "2026-12-02T08:00:00+07:00",
            "msg_id": "m-%d" % seq, "task_id": None,
        }
        if to_account is not None:
            record["to_account"] = to_account
        with open(self.root / "center_messages.jsonl", "a",
                  encoding="utf-8") as handle:
            handle.write(json.dumps(
                {"seq": seq, "at": record["created_at"],
                 "msg_id": record["msg_id"], "record": record}) + "\n")

    def _claim_with_attempts(self, room, seqs, attempts):
        self.assertTrue(center_claims.claim_room(
            self.root, ACC, room, "center_dispatcher:1", now=1000.0,
            wake_id="w1", seqs=seqs))
        key = center_claims.chat_room_key(room)
        for emitted_at in attempts:
            self.assertTrue(center_claims.mark_wake_emitted(
                self.root, ACC, key, wake_id="w1", now=emitted_at))

    def test_rewake_blocked_by_chat_cap(self):
        self._write_message(1, "dm:%s" % ACC, "owner")
        self._write_message(2, "chung", "muse-1996", [ACC])
        # Mot worker chat khac da ack va dang chiem suat chat duy nhat.
        self.assertTrue(center_claims.claim_room(
            self.root, ACC, "chung", "center_dispatcher:1", now=1000.0,
            wake_id="w-chung", seqs=[2]))
        self.assertTrue(center_claims.ack_start(
            self.root, ACC, center_claims.chat_room_key("chung"),
            wake_id="w-chung", now=1000.0))
        self._claim_with_attempts("dm:%s" % ACC, [1], [1000.0])

        plan = center_dispatcher.plan_chat_for_account(
            self.root, ACC, now=1300.0)
        self.assertIsNone(plan)

    def test_rewake_before_three_attempts_still_rewakes(self):
        self._write_message(1, "chung", "muse-1996", [ACC])
        self._claim_with_attempts("chung", [1], [1000.0, 1300.0])
        plan = center_dispatcher.plan_chat_for_account(
            self.root, ACC, now=1600.0)
        self.assertIsNotNone(plan)
        self.assertTrue(plan.get("rewake"))
        self.assertEqual(plan["wake_id"], "w1")

    def test_discussion_rewake_defers_after_three_attempts(self):
        self._write_message(1, "chung", "muse-1996", [ACC])
        self._claim_with_attempts(
            "chung", [1], [1000.0, 1300.0, 1600.0])

        plan = center_dispatcher.plan_chat_for_account(
            self.root, ACC, now=1900.0)
        self.assertIsNone(plan)
        self.assertIsNone(center_claims.holder_of(
            self.root, ACC, center_claims.chat_room_key("chung")))
        self.assertEqual(center_dispatcher._parked_seqs(
            self.root, ACC, "chung", 1900.0), {1})
        self.assertIsNone(center_dispatcher.plan_chat_for_account(
            self.root, ACC, now=2799.0))

        plan_after = center_dispatcher.plan_chat_for_account(
            self.root, ACC, now=2800.0)
        self.assertIsNotNone(plan_after)
        self.assertEqual(plan_after["seqs"], [1])
        self.assertNotEqual(plan_after["wake_id"], "w1")

    def test_owner_rewake_slows_and_alerts_after_three_attempts(self):
        room = "dm:%s" % ACC
        self._write_message(1, room, "owner")
        self._claim_with_attempts(room, [1], [1000.0, 1300.0, 1600.0])

        # Du han ack 300s sau lan phat thu 3 nhung chua du nhip
        # gian 900s: chua rewake, nhung da co canh bao.
        self.assertIsNone(center_dispatcher.plan_chat_for_account(
            self.root, ACC, now=1900.0))
        self.assertIsNotNone(center_claims.holder_of(
            self.root, ACC, center_claims.chat_room_key(room)))
        # Sweep claim viec khong duoc go claim chat dang gian nhip,
        # neu khong attempts se bi reset o chu ky sau.
        center_dispatcher._sweep_reserved_claims(
            self.root, ACC, [], 1900.0, lambda msg: None)
        self.assertIsNotNone(center_claims.holder_of(
            self.root, ACC, center_claims.chat_room_key(room)))
        alerts_path = self.root / "center" / "cap_alerts.jsonl"
        alerts = [json.loads(line) for line in alerts_path.read_text(
            encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["key"], "chat_rewake|%s|%s" % (ACC, room))

        self.assertIsNone(center_dispatcher.plan_chat_for_account(
            self.root, ACC, now=2499.0))
        plan = center_dispatcher.plan_chat_for_account(
            self.root, ACC, now=2500.0)
        self.assertIsNotNone(plan)
        self.assertTrue(plan.get("rewake"))
        self.assertEqual(plan["wake_id"], "w1")

        alerts_after = [json.loads(line) for line in alerts_path.read_text(
            encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(alerts_after), 1)


if __name__ == "__main__":
    unittest.main()
