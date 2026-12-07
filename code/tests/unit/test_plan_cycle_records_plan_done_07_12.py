#!/usr/bin/env python3
"""Test sua plan_done 07/12/2026: run_planning (duong chay that cua
hook) phai ghi moc plan_done vao file nhip tim, neu khong canh bao
heartbeat_stale khong bao gio keu va khong do duoc khoang trong khi
may bi thay.

unittest, stdlib-only, du lieu gia, khong secret that, khong mang.
"""

import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "muse-side"))
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT.parent / "multibot-runtime" / "ops"))

import center_heartbeat  # noqa: E402
import center_plan_cycle  # noqa: E402

ME = "muse-chinh"


def _write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


class PlanCycleRecordsPlanDoneTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        # Chi can ten file cau hinh de discover_center_accounts thay
        # tai khoan; planner khong doc secret trong test nay.
        _write_json(self.root / "center-config" / ("%s.json" % ME), {
            "endpoint": "http://127.0.0.1:1",
            "receiver_endpoint": "http://127.0.0.1:1",
            "fetch_secret": "TEST-FAKE-FETCH",
            "push_secret": "TEST-FAKE-PUSH",
            "via_proxy": False,
        })

    def tearDown(self):
        self.tmp.cleanup()

    def _heartbeat(self):
        return center_heartbeat.read_heartbeat(self.root, ME)

    def test_run_planning_records_plan_done(self):
        """Chu ky day du ghi first/last_plan_done_at + boot_id."""
        before = time.time()
        plan, chats, stuck, summaries = center_plan_cycle.run_planning(
            self.root)
        after = time.time()
        self.assertIsInstance(plan, list)
        state = self._heartbeat()
        self.assertIsNotNone(state["first_plan_done_at"])
        self.assertIsNotNone(state["last_plan_done_at"])
        self.assertGreaterEqual(state["first_plan_done_at"], before)
        self.assertLessEqual(state["last_plan_done_at"], after)
        self.assertEqual(state["first_plan_done_at"],
                         state["last_plan_done_at"])
        self.assertIsNotNone(state["boot_id"])
        self.assertIsNotNone(state["updated_at"])

    def test_second_cycle_updates_last_only(self):
        """Chu ky 2 giu nguyen first, cap nhat last."""
        center_plan_cycle.run_planning(self.root)
        first = self._heartbeat()
        time.sleep(0.05)
        center_plan_cycle.run_planning(self.root)
        second = self._heartbeat()
        self.assertEqual(second["first_plan_done_at"],
                         first["first_plan_done_at"])
        self.assertGreaterEqual(second["last_plan_done_at"],
                                first["last_plan_done_at"])

    def test_chat_only_cycle_still_records(self):
        """Chu ky chi-chat (include_tasks=False) van ghi moc."""
        center_plan_cycle.run_planning(
            self.root, include_tasks=False)
        state = self._heartbeat()
        self.assertIsNotNone(state["last_plan_done_at"])

    def test_stale_check_fires_after_fix(self):
        """Sau khi co moc, stale_check keu khi moc cu hon 600 giay
        va im khi moc tuoi — canh bao heartbeat_stale het mu."""
        center_plan_cycle.run_planning(self.root)
        state = self._heartbeat()
        last = state["last_plan_done_at"]
        self.assertIsNone(center_heartbeat.stale_check(
            self.root, ME, now=last + 10))
        stale = center_heartbeat.stale_check(
            self.root, ME, now=last + 601)
        self.assertIsNotNone(stale)
        self.assertAlmostEqual(stale["age_seconds"], 601, delta=1)

    def test_boot_change_keeps_gap(self):
        """Boot doi: moc plan_done cuoi cua boot truoc duoc giu de
        tinh khoang trong."""
        center_plan_cycle.run_planning(self.root)
        before = self._heartbeat()
        transition = center_heartbeat.record_boot(
            self.root, ME, "boot-moi-07-12",
            now=before["last_plan_done_at"] + 900)
        self.assertIsNotNone(transition)
        self.assertAlmostEqual(transition["gap_seconds"], 900, delta=1)
        self.assertEqual(
            transition["previous_boot_last_plan_done_at"],
            before["last_plan_done_at"])

    def test_heartbeat_failure_does_not_break_planning(self):
        """Loi ghi nhip tim khong duoc lam hong chu ky lap ke hoach."""
        original = center_heartbeat.record_plan_done

        def _boom(*args, **kwargs):
            raise RuntimeError("TEST-FAKE-heartbeat-loi")

        center_heartbeat.record_plan_done = _boom
        try:
            plan, chats, stuck, summaries = (
                center_plan_cycle.run_planning(self.root))
            self.assertIsInstance(plan, list)
        finally:
            center_heartbeat.record_plan_done = original

    def test_two_threads_planning_concurrently(self):
        """Xen ke hai luong: hai chu ky chay song song tren cung root
        (khoa planner + khoa heartbeat rieng) — khong treo, file
        nhip tim con nguyen, moc plan_done co gia tri."""
        errors = []

        def _run():
            try:
                center_plan_cycle.run_planning(self.root)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=_run) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
            self.assertFalse(thread.is_alive(),
                             "chu ky lap ke hoach bi treo")
        self.assertEqual(errors, [])
        state = self._heartbeat()
        self.assertIsNotNone(state["last_plan_done_at"])

    def test_dry_run_writes_nothing_to_real_root(self):
        """Dry-run khong ghi nhip tim vao root that."""
        code = center_plan_cycle.main([
            "--root", str(self.root),
            "--account-id", ME, "--dry-run"])
        self.assertEqual(code, 0)
        self.assertFalse(
            (self.root / "center_heartbeat").exists(),
            "dry-run khong duoc ghi file nhip tim vao root that")


if __name__ == "__main__":
    unittest.main()
