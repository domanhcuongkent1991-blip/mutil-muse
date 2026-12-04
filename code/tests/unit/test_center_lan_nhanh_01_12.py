"""Test giai doan 1 lan nhanh 01/12: khoa planner, snapshot the he,
khong go claim da phat wake, flush nhieu dong co khoa."""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "muse-side"))
sys.path.insert(0, str(ROOT.parent / "multibot-runtime" / "ops"))

_IMPORT_ERROR = None
try:
    import center_claims  # noqa: E402
    import center_discussion  # noqa: E402
    import center_dispatcher  # noqa: E402
    import center_fetcher  # noqa: E402
    import center_outbox  # noqa: E402
    import center_plan_cycle  # noqa: E402
except ImportError as _exc:  # cay dich thieu module muse-side/ops
    _IMPORT_ERROR = _exc


def setUpModule():
    if _IMPORT_ERROR is not None:
        raise unittest.SkipTest(
            "pham vi cay dich khong co module muse-side/ops: %s"
            % _IMPORT_ERROR)

import dispatcher  # noqa: E402

ACC = "muse-chinh"
TASK = "t-0123456789ab"


class LanNhanhStage1Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_release_room_cli_keeps_claim_after_wake_emitted(self):
        self.assertTrue(center_claims.claim_room(
            self.root, ACC, "chung", "center_dispatcher:1",
            now=1000.0, wake_id="w-1"))
        self.assertTrue(center_claims.mark_wake_emitted(
            self.root, ACC, center_claims.chat_room_key("chung"),
            wake_id="w-1", now=1005.0))
        args = types.SimpleNamespace(
            root=str(self.root), account_id=ACC, room="chung",
            holder="center_dispatcher:1")
        self.assertEqual(center_claims._cli_release_room(args), 0)
        self.assertIsNotNone(center_claims.holder_of(
            self.root, ACC, center_claims.chat_room_key("chung")))

    def test_release_task_cli_keeps_claim_after_wake_emitted(self):
        self.assertTrue(center_claims.claim(
            self.root, ACC, TASK, "center_dispatcher:1",
            now=1000.0, wake_id="w-1"))
        self.assertTrue(center_claims.mark_wake_emitted(
            self.root, ACC, TASK, wake_id="w-1", now=1005.0))
        args = types.SimpleNamespace(
            root=str(self.root), account_id=ACC, task_id=TASK,
            holder="center_dispatcher:1")
        self.assertEqual(center_claims._cli_release_task(args), 0)
        self.assertIsNotNone(center_claims.holder_of(
            self.root, ACC, TASK))

    def test_flush_many_stops_on_error_and_respects_limit(self):
        calls = []

        def fake_flush(root, account_id=None, config=None, log_fn=None,
                       alert_fn=None, http_post_fn=None):
            calls.append(1)
            if len(calls) == 2:
                return {"sent": 0, "duplicates": 0, "dropped": 0,
                        "pending": 2, "error": "http_429"}
            return {"sent": 1, "duplicates": 0, "dropped": 0,
                    "pending": 3, "error": None}

        with mock.patch.object(center_outbox, "_flush_locked", fake_flush):
            total = center_outbox.flush_many(
                self.root, account_id=ACC, max_lines=3)
        self.assertEqual(len(calls), 2)
        self.assertEqual(total["sent"], 1)

    def test_planner_lock_serializes_cycles(self):
        active = {"now": 0, "max": 0}
        guard = threading.Lock()

        def fake_cycle(root, account_id, deps=None, now=None):
            with guard:
                active["now"] += 1
                active["max"] = max(active["max"], active["now"])
            time.sleep(0.05)
            with guard:
                active["now"] -= 1
            return {"ok": True}

        with mock.patch.object(
                center_fetcher, "discover_center_accounts",
                return_value=[ACC]), mock.patch.object(
                center_dispatcher, "run_cycle_for_account", fake_cycle):
            threads = [threading.Thread(
                target=center_dispatcher.run_cycle,
                args=(str(self.root),)) for _ in range(3)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(active["max"], 1)
        metrics = (self.root / "center_metrics.jsonl").read_text(
            encoding="utf-8").strip().splitlines()
        self.assertEqual(len(metrics), 3)

    def test_snapshot_generation_increments(self):
        stats = {"account_id": ACC, "cursor_after": 10}
        with mock.patch.object(
                center_fetcher, "load_center_configs",
                return_value={ACC: {}}), mock.patch.object(
                center_fetcher, "_fetch_one_account", return_value=stats):
            center_fetcher._run_cycle_locked(
                str(self.root), None, lambda *a: None, lambda *a: None)
            center_fetcher._run_cycle_locked(
                str(self.root), None, lambda *a: None, lambda *a: None)
        data = json.loads((self.root / "center_snapshot_gen.json")
                          .read_text(encoding="utf-8"))
        self.assertEqual(data["generation"], 2)
        self.assertEqual(data["accounts"][ACC], 10)

    def test_snapshot_not_published_on_fetch_error(self):
        stats = {"account_id": ACC, "cursor_after": 0,
                 "error": "transport"}
        with mock.patch.object(
                center_fetcher, "load_center_configs",
                return_value={ACC: {}}), mock.patch.object(
                center_fetcher, "_fetch_one_account", return_value=stats):
            center_fetcher._run_cycle_locked(
                str(self.root), None, lambda *a: None, lambda *a: None)
        self.assertFalse((self.root / "center_snapshot_gen.json").exists())

    def test_flush_lock_serializes_and_cursor_monotonic(self):
        active = {"now": 0, "max": 0}
        guard = threading.Lock()

        def fake_locked(root, account_id=None, config=None, log_fn=None,
                        alert_fn=None, http_post_fn=None):
            with guard:
                active["now"] += 1
                active["max"] = max(active["max"], active["now"])
            time.sleep(0.03)
            with guard:
                active["now"] -= 1
            return {"sent": 1}

        with mock.patch.object(center_outbox, "_flush_locked", fake_locked):
            threads = [threading.Thread(
                target=center_outbox.flush,
                args=(str(self.root),)) for _ in range(3)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(active["max"], 1)
        cursor = self.root / "cursor.json"
        center_outbox.save_cursor(cursor, 5)
        center_outbox.save_cursor(cursor, 2)
        self.assertEqual(center_outbox.load_cursor(cursor)["line"], 5)

    def test_planner_metric_and_chat_only(self):
        (self.root / "center-config").mkdir(parents=True)
        (self.root / "center-config" / (ACC + ".json")).write_text(
            "{}", encoding="utf-8")
        record = {"kind": "hoi", "room": "chung",
                  "from_account": "owner", "to_account": [ACC],
                  "body": "TEST", "created_at": "2026-12-01T16:00:00+07:00",
                  "msg_id": "m-test", "task_id": None}
        (self.root / "center_messages.jsonl").write_text(json.dumps(
            {"seq": 1, "at": record["created_at"], "kind": "message",
             "msg_id": "m-test", "record": record}) + "\n",
            encoding="utf-8")
        tasks, chats, _stuck, _summary = center_plan_cycle.run_planning(
            str(self.root), include_tasks=False)
        self.assertEqual(tasks, [])
        self.assertEqual(len(chats), 1)
        metrics = (self.root / "center_metrics.jsonl").read_text(
            encoding="utf-8")
        self.assertIn("plan_done", metrics)

    def _write_chung_messages(self, seqs):
        lines = []
        for seq in seqs:
            record = {"kind": "hoi", "room": "chung",
                      "from_account": "owner", "to_account": [ACC],
                      "body": "TEST %d" % seq,
                      "created_at": "2026-12-01T19:00:00+07:00",
                      "msg_id": "m-%d" % seq, "task_id": None}
            lines.append(json.dumps(
                {"seq": seq, "at": record["created_at"],
                 "kind": "message", "msg_id": record["msg_id"],
                 "record": record}))
        (self.root / "center_messages.jsonl").write_text(
            "\n".join(lines) + "\n", encoding="utf-8")

    def test_completed_chat_claim_released_before_cap(self):
        self._write_chung_messages([1, 2])
        self.assertTrue(center_claims.claim_room(
            self.root, ACC, "chung", "center_dispatcher:1",
            now=1000.0, wake_id="w-old", seqs=[1]))
        self.assertTrue(center_claims.ack_start(
            self.root, ACC, center_claims.chat_room_key("chung"),
            wake_id="w-old", now=1001.0))
        state_dir = self.root / "center_chat_state"
        state_dir.mkdir(parents=True)
        (state_dir / (ACC + ".json")).write_text(json.dumps(
            {"account_id": ACC,
             "rooms": {"chung": {"replied_up_to_seq": 1}}}),
            encoding="utf-8")
        plan = center_dispatcher.plan_chat_for_account(
            str(self.root), ACC, now=1010.0)
        self.assertIsNotNone(plan)
        self.assertEqual(plan["seqs"], [2])

    def _write_chat_state(self, marker=0, handled=None):
        state_dir = self.root / "center_chat_state"
        state_dir.mkdir(parents=True, exist_ok=True)
        entry = {"replied_up_to_seq": marker}
        if handled is not None:
            entry["handled_seqs"] = handled
        (state_dir / (ACC + ".json")).write_text(json.dumps(
            {"account_id": ACC, "rooms": {"chung": entry}}),
            encoding="utf-8")

    def test_stale_reserved_claim_seqs_do_not_rewake(self):
        # muse-1992-a: claim cu mang [10, 11, 12] nhung moc da qua
        # 11 va 12 da handled -> brief se rong, planner khong duoc
        # phat wake lai va phai go claim cu.
        self._write_chung_messages([10, 11, 12])
        self._write_chat_state(marker=11, handled=[12])
        self.assertTrue(center_claims.claim_room(
            self.root, ACC, "chung", "center_dispatcher:1",
            now=1000.0, wake_id="w-old", seqs=[10, 11, 12]))
        self.assertTrue(center_claims.mark_wake_emitted(
            self.root, ACC, center_claims.chat_room_key("chung"),
            wake_id="w-old", now=1001.0))
        plan = center_dispatcher.plan_chat_for_account(
            str(self.root), ACC, now=2000.0)
        self.assertIsNone(plan)
        self.assertIsNone(center_claims.holder_of(
            self.root, ACC, center_claims.chat_room_key("chung")))

    def test_running_claim_released_when_no_room_eligible(self):
        # Worker ack xong, brief rong vi moc da qua seq, worker ket
        # thuc im lang: chu ky sau planner phai go claim du khong
        # con phong nao du dieu kien wake.
        self._write_chung_messages([10])
        self._write_chat_state(marker=10)
        self.assertTrue(center_claims.claim_room(
            self.root, ACC, "chung", "center_dispatcher:1",
            now=1000.0, wake_id="w-old", seqs=[10]))
        self.assertTrue(center_claims.ack_start(
            self.root, ACC, center_claims.chat_room_key("chung"),
            wake_id="w-old", now=1001.0))
        plan = center_dispatcher.plan_chat_for_account(
            str(self.root), ACC, now=1010.0)
        self.assertIsNone(plan)
        self.assertIsNone(center_claims.holder_of(
            self.root, ACC, center_claims.chat_room_key("chung")))

    def test_reserved_claim_with_stale_snapshot_replanned_fresh(self):
        self._write_chung_messages([10, 11, 12])
        self._write_chat_state(marker=11)
        self.assertTrue(center_claims.claim_room(
            self.root, ACC, "chung", "center_dispatcher:1",
            now=1000.0, wake_id="w-old", seqs=[10, 11, 12]))
        self.assertTrue(center_claims.mark_wake_emitted(
            self.root, ACC, center_claims.chat_room_key("chung"),
            wake_id="w-old", now=1001.0))
        plan = center_dispatcher.plan_chat_for_account(
            str(self.root), ACC, now=2000.0)
        self.assertIsNotNone(plan)
        self.assertEqual(plan["seqs"], [12])
        self.assertNotEqual(plan["wake_id"], "w-old")

    def test_reserved_claim_with_wake_emitted_waits_for_ack(self):
        self._write_chung_messages([1])
        self.assertTrue(center_claims.claim_room(
            self.root, ACC, "chung", "center_dispatcher:1",
            now=1000.0, wake_id="w-1", seqs=[1]))
        self.assertTrue(center_claims.mark_wake_emitted(
            self.root, ACC, center_claims.chat_room_key("chung"),
            wake_id="w-1", now=1001.0))
        plan = center_dispatcher.plan_chat_for_account(
            str(self.root), ACC, now=1005.0)
        self.assertIsNone(plan)

    def test_telegram_blocked_lane_does_not_stop_bot_retries(self):
        entries = [
            {"delivery_id": "d1", "chat_id": "blocked"},
            {"delivery_id": "d2", "chat_id": "ok"},
        ]
        outcomes = iter([
            {"status": "backoff", "blocked": True},
            {"status": "sent"},
        ])

        class FakeSender:
            def send_queued(self, entry):
                return next(outcomes)

        updated = []
        with mock.patch.object(
                dispatcher.delivery, "due_entries", return_value=entries), \
                mock.patch.object(
                    dispatcher.delivery, "was_sent", return_value=False), \
                mock.patch.object(
                    dispatcher.delivery, "update_entry",
                    side_effect=lambda root, bot, entry: updated.append(entry)), \
                mock.patch.object(dispatcher.journal, "append_outgoing"):
            attempted = dispatcher._run_retries(
                str(self.root), ["bot-telegram"], FakeSender(), 1000.0,
                lambda *a: None)
        self.assertEqual(attempted, 2)
        self.assertEqual(updated[0]["next_retry_ts"], 1300.0)


class DirectQuestionAfterRoundClosedTest(unittest.TestCase):
    """02/12: vong 1-1 dong 5/5 khong chan tin hoi truc tiep moi."""

    def _hoi(self, seq, sender, to):
        return {"seq": seq, "record": {
            "kind": "hoi", "from_account": sender,
            "to_account": [to], "room": "chung", "body": "hoi"}}

    def _closed_round_messages(self):
        # 5 luot xen ke: opener muse-chinh <-> muse-1996 -> dong.
        msgs = []
        seq = 1
        for i in range(5):
            sender, to = (("muse-chinh", "muse-1996") if i % 2 == 0
                          else ("muse-1996", "muse-chinh"))
            msgs.append(self._hoi(seq, sender, to))
            seq += 1
        return msgs, seq

    def test_direct_question_after_closed_round_wakes(self):
        msgs, seq = self._closed_round_messages()
        rounds = center_discussion.compute_discussion_rounds(msgs)
        self.assertTrue(center_discussion.is_round_closed_for_message(
            rounds, "chung", "muse-chinh", ["muse-1996"]))
        probe = self._hoi(seq, "muse-chinh", "muse-1996")
        rounds = center_discussion.compute_discussion_rounds(
            msgs + [probe])
        self.assertFalse(center_discussion.is_round_closed_for_message(
            rounds, "chung", "muse-chinh", ["muse-1996"]))
        ctx = {"replied_up_to_seq": seq - 1, "handled_seqs": set(),
               "source_msg_ids": set(), "discussion_rounds": rounds,
               "participating": True, "discussion_enabled": True}
        failed = center_dispatcher.check_chat_wake(
            probe["record"], seq, "muse-1996", ctx)
        self.assertNotIn("W7", failed)

    def test_non_opener_message_after_closed_round_still_blocked(self):
        msgs, seq = self._closed_round_messages()
        cont = self._hoi(seq, "muse-1996", "muse-chinh")
        rounds = center_discussion.compute_discussion_rounds(
            msgs + [cont])
        self.assertTrue(center_discussion.is_round_closed_for_message(
            rounds, "chung", "muse-1996", ["muse-chinh"]))
        ctx = {"replied_up_to_seq": seq - 1, "handled_seqs": set(),
               "source_msg_ids": set(), "discussion_rounds": rounds,
               "participating": True, "discussion_enabled": True}
        failed = center_dispatcher.check_chat_wake(
            cont["record"], seq, "muse-chinh", ctx)
        self.assertIn("W7", failed)


if __name__ == "__main__":
    unittest.main()
