#!/usr/bin/env python3
"""Test lich su boot trong file nhip tim (07/12/2026).

Goc: file nhip tim chi giu boot hien tai + moc plan_done cuoi
cua 1 boot truoc (previous_boot_last_plan_done_at), khong luu
lich su — khong do duoc khoang trong qua nhieu lan may bi thay.

Sau sua: moi lan doi boot, boot cu duoc ghi vao ``boot_history``
(toi da 50 muc) kem gap_seconds; ``boot_gaps`` tra ve cac
khoang trong do duoc theo thu tu cu -> moi. Ghi lich su di qua
khoa flock san co (khong them khoa moi — python_race_discipline).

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

import center_heartbeat  # noqa: E402

ME = "muse-chinh"
T0 = 1_700_000_000.0


class BootHistoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _state(self):
        return center_heartbeat.read_heartbeat(self.root, ME)

    def test_first_boot_has_empty_history(self):
        """Boot dau tien: chua co boot cu nen lich su rong."""
        center_heartbeat.record_boot(self.root, ME, "boot-a", now=T0)
        center_heartbeat.record_plan_done(
            self.root, ME, now=T0 + 30, boot_id="boot-a")
        state = self._state()
        self.assertEqual(state["boot_history"], [])
        self.assertEqual(center_heartbeat.boot_gaps(state), [])

    def test_boot_change_appends_history_with_gap(self):
        """Doi boot: boot cu vao lich su kem khoang trong; truong
        previous_boot_last_plan_done_at cu van giu (tuong thich)."""
        center_heartbeat.record_plan_done(
            self.root, ME, now=T0, boot_id="boot-a")
        center_heartbeat.record_poll_ok(
            self.root, ME, now=T0 + 45, boot_id="boot-a")
        center_heartbeat.record_plan_done(
            self.root, ME, now=T0 + 600, boot_id="boot-a")
        transition = center_heartbeat.record_boot(
            self.root, ME, "boot-b", now=T0 + 3600)
        # Khoang trong = luc phat hien boot moi - plan_done cuoi
        # boot cu (T0+600) = 3000 giay.
        self.assertEqual(transition["gap_seconds"], 3000)
        state = self._state()
        self.assertEqual(state["previous_boot_last_plan_done_at"],
                         T0 + 600)
        self.assertEqual(len(state["boot_history"]), 1)
        entry = state["boot_history"][0]
        self.assertEqual(entry["boot_id"], "boot-a")
        self.assertEqual(entry["boot_first_seen_at"], T0)
        self.assertEqual(entry["first_plan_done_at"], T0)
        self.assertEqual(entry["last_plan_done_at"], T0 + 600)
        self.assertEqual(entry["first_poll_ok_at"], T0 + 45)
        self.assertEqual(entry["last_poll_ok_at"], T0 + 45)
        self.assertEqual(entry["ended_at"], T0 + 3600)
        self.assertEqual(entry["gap_seconds"], 3000)
        self.assertEqual(center_heartbeat.boot_gaps(state), [3000.0])

    def test_history_accumulates_across_boots(self):
        """3 boot lien tiep: lich su 2 muc theo thu tu cu -> moi,
        gap do duoc tung chang."""
        center_heartbeat.record_plan_done(
            self.root, ME, now=T0, boot_id="boot-a")
        center_heartbeat.record_boot(
            self.root, ME, "boot-b", now=T0 + 3600)
        center_heartbeat.record_plan_done(
            self.root, ME, now=T0 + 3690, boot_id="boot-b")
        center_heartbeat.record_boot(
            self.root, ME, "boot-c", now=T0 + 5400)
        state = self._state()
        self.assertEqual(len(state["boot_history"]), 2)
        self.assertEqual(
            [e["boot_id"] for e in state["boot_history"]],
            ["boot-a", "boot-b"])
        self.assertEqual(
            [e["gap_seconds"] for e in state["boot_history"]],
            [3600, 1710])
        self.assertEqual(
            center_heartbeat.boot_gaps(state), [3600.0, 1710.0])

    def test_boot_without_plan_done_gap_none(self):
        """Boot cu chua co plan_done nao: gap None, boot_gaps bo
        qua muc do (khong tinh la 0)."""
        center_heartbeat.record_boot(self.root, ME, "boot-a", now=T0)
        center_heartbeat.record_boot(
            self.root, ME, "boot-b", now=T0 + 900)
        state = self._state()
        self.assertEqual(len(state["boot_history"]), 1)
        self.assertIsNone(state["boot_history"][0]["gap_seconds"])
        self.assertEqual(center_heartbeat.boot_gaps(state), [])

    def test_history_capped_at_50(self):
        """52 boot: chi giu 50 muc gan nhat, muc cu nhat roi."""
        for index in range(52):
            boot_id = "boot-%d" % index
            center_heartbeat.record_plan_done(
                self.root, ME, now=T0 + index * 100, boot_id=boot_id)
        state = self._state()
        history = state["boot_history"]
        self.assertEqual(len(history), 50)
        self.assertEqual(history[0]["boot_id"], "boot-1")
        self.assertEqual(history[-1]["boot_id"], "boot-50")
        self.assertEqual(len(center_heartbeat.boot_gaps(state)), 50)

    def test_old_file_without_history_loads(self):
        """File cu (truoc 07/12, khong co boot_history) van doc
        duoc; lan doi boot sau do bat dau ghi lich su binh thuong."""
        path = center_heartbeat.heartbeat_path(self.root, ME)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "account_id": ME, "boot_id": "boot-a",
            "boot_first_seen_at": T0,
            "first_plan_done_at": T0, "last_plan_done_at": T0 + 60,
            "first_poll_ok_at": None, "last_poll_ok_at": None,
            "previous_boot_last_plan_done_at": None,
            "updated_at": T0 + 60}), encoding="utf-8")
        state = self._state()
        self.assertEqual(state["boot_history"], [])
        center_heartbeat.record_boot(
            self.root, ME, "boot-b", now=T0 + 3600)
        state = self._state()
        self.assertEqual(len(state["boot_history"]), 1)
        self.assertEqual(state["boot_history"][0]["boot_id"], "boot-a")

    def test_corrupt_history_normalized(self):
        """boot_history khong phai danh sach (file la) -> doc ve []."""
        path = center_heartbeat.heartbeat_path(self.root, ME)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "account_id": ME, "boot_id": "boot-a",
            "boot_history": "hong", "updated_at": T0}),
            encoding="utf-8")
        self.assertEqual(self._state()["boot_history"], [])

    def test_plan_done_boot_change_appends_history(self):
        """record_plan_done kem boot_id moi cung ghi lich su
        (duong ghi cua chu ky lap ke hoach, khong chi record_boot)."""
        center_heartbeat.record_plan_done(
            self.root, ME, now=T0, boot_id="boot-a")
        center_heartbeat.record_plan_done(
            self.root, ME, now=T0 + 1800, boot_id="boot-b")
        state = self._state()
        self.assertEqual(len(state["boot_history"]), 1)
        self.assertEqual(state["boot_history"][0]["boot_id"], "boot-a")
        self.assertEqual(state["boot_history"][0]["gap_seconds"], 1800)

    def test_concurrent_boot_changes_keep_history(self):
        """Xen ke 3 luong doi boot (15 boot khac nhau): moi boot bi
        thay deu co dung 1 muc lich su, khong mat, khong trung."""
        center_heartbeat.record_plan_done(
            self.root, ME, now=T0, boot_id="boot-0")
        errors = []

        def _change(start):
            try:
                for index in range(start, start + 5):
                    center_heartbeat.record_boot(
                        self.root, ME, "boot-%d" % index,
                        now=T0 + index * 100)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=_change, args=(start,))
                   for start in (1, 6, 11)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
            self.assertFalse(thread.is_alive(),
                             "ghi nhip tim bi treo")
        self.assertEqual(errors, [])
        state = self._state()
        history = state["boot_history"]
        self.assertEqual(len(history), 15)
        boot_ids = [entry["boot_id"] for entry in history]
        self.assertEqual(len(set(boot_ids)), 15)
        self.assertEqual(
            set(boot_ids),
            {"boot-%d" % index for index in range(16)}
            - {state["boot_id"]})


if __name__ == "__main__":
    unittest.main()
