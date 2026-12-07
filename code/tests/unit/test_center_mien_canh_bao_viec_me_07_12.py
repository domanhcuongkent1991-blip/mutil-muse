#!/usr/bin/env python3
"""Test mien canh bao cham cho viec me (07/12/2026).

Goc: _check_slow_assignees ban alert khi assignee chua co ten
trong reported_by qua 5 phut, khong phan biet viec me/viec la;
bao-cao khong ghi vao reported_by nen moc khong bao gio don.
Viec me t-453b53bed654 bi canh bao don 4 lan (15:41/16:06/16:36/
17:36 ngay 07/12/2026) trong luc viec con van chay.

Sau sua: viec me co viec con moi cap nhat trong 60 phut (hoac
bao-cao gan viec me trong 60 phut) thi mien canh bao; moc cham
cu duoc don + re-arm dedup. Het 60 phut khong tien trien thi
dong ho 5 phut chay lai tu dau.

unittest, stdlib-only, du lieu gia, khong secret that, khong mang.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "muse-side"))
sys.path.insert(0, str(REPO_ROOT))

import center_dispatcher  # noqa: E402
from muse_common import epoch_to_iso  # noqa: E402

ME = "muse-chinh"
PARENT = "t-453b53bed654"
T0 = 1_700_000_000.0


def _item(task_id, assigned_to, status="dang-lam", parent_task_id=None,
          updated_at=None, reported_by=None):
    record = {
        "task_id": task_id, "title": "Viec", "body": "Noi dung",
        "kind": "khac", "created_by": "owner",
        "assigned_from": "owner", "assigned_to": assigned_to,
        "reported_by": reported_by or [], "refused_by": [],
        "status": status,
        "created_at": epoch_to_iso(T0),
        "updated_at": epoch_to_iso(updated_at if updated_at is not None
                                   else T0),
        "seen_at": None, "history": [],
        "parent_task_id": parent_task_id,
    }
    return {"task_id": task_id, "record": record,
            "path": None, "seq": 1}


def _parent_item(updated_at=None):
    return _item(PARENT, [ME], updated_at=updated_at)


def _child_item(task_id, updated_at, status="dang-lam"):
    return _item(task_id, ["muse-1992-a"], status=status,
                 parent_task_id=PARENT, updated_at=updated_at)


class ParentSlowAlertTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.fired = []
        self._original_fire = center_dispatcher._fire_alert

        def _fake_fire(root, account_id, alert_kind, dedup_key,
                       text, detail=None, fingerprint=None):
            self.fired.append({
                "account_id": account_id, "alert_kind": alert_kind,
                "dedup_key": dedup_key, "text": text,
                "detail": detail, "fingerprint": fingerprint})
            return True

        center_dispatcher._fire_alert = _fake_fire

    def tearDown(self):
        center_dispatcher._fire_alert = self._original_fire
        self.tmp.cleanup()

    def _check(self, own, now, all_tasks=None):
        center_dispatcher._check_slow_assignees(
            self.root, ME, own, now, lambda msg: None,
            all_tasks if all_tasks is not None else own)

    def _slow_first_seen(self):
        state = center_dispatcher._load_cap_state(self.root)
        return state.get("slow_first_seen") or {}

    def _seed_slow_marker(self, now):
        center_dispatcher._save_cap_state(self.root, {
            "cap_consec": 0, "cap_first_seen": 0,
            "slow_first_seen": {"%s|%s" % (PARENT, ME): now},
            "blocked": {}})

    def _write_bao_cao(self, task_id, at, seq=1):
        path = self.root / "center_messages.jsonl"
        entry = {"seq": seq, "at": epoch_to_iso(at),
                 "msg_id": "m-test%03d" % seq,
                 "record": {"schema_version": 2,
                            "msg_id": "m-test%03d" % seq,
                            "from_account": ME, "to_account": None,
                            "kind": "bao-cao", "task_id": task_id,
                            "body": "Bao cao tien do",
                            "created_at": epoch_to_iso(at),
                            "room": "chung"}}
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def test_parent_exempt_when_child_updated_within_60_min(self):
        """Tai hien dung su co 07/12: viec con cap nhat 10 phut
        truoc thi viec me khong bi canh bao, moc cu duoc don."""
        now = T0 + 7200
        self._seed_slow_marker(now - 3600)
        own = [_parent_item()]
        all_tasks = own + [_child_item("t-0000000000c1", now - 600)]
        self._check(own, now, all_tasks)
        self.assertEqual(self.fired, [])
        self.assertEqual(self._slow_first_seen(), {})

    def test_parent_alerts_when_child_stale_over_60_min(self):
        """Het 60 phut khong tien trien: dong ho 5 phut chay lai
        tu dau roi alert keu nhu viec la."""
        now = T0 + 7200
        own = [_parent_item()]
        all_tasks = own + [_child_item("t-0000000000c1", now - 3700)]
        self._check(own, now - 3600, all_tasks)  # con moi 100s: mien
        self.assertEqual(self.fired, [])
        self._check(own, now, all_tasks)  # con da cu 3700s: dat moc
        self.assertEqual(self.fired, [])
        self._check(own, now + 301, all_tasks)  # qua 5 phut: keu
        self.assertEqual(len(self.fired), 1)
        self.assertEqual(self.fired[0]["dedup_key"],
                         "slow|%s|%s" % (PARENT, ME))
        self.assertIn(PARENT, self.fired[0]["text"])

    def test_leaf_task_still_alerts(self):
        """Viec la (khong co viec con) giu nguyen luat cu."""
        now = T0 + 7200
        own = [_item("t-0000000000aa", [ME])]
        self._check(own, now, own)
        self.assertEqual(self.fired, [])
        self._check(own, now + 301, own)
        self.assertEqual(len(self.fired), 1)

    def test_parent_exempt_via_recent_bao_cao(self):
        """Khong co viec con moi, nhung co bao-cao gan viec me
        trong 60 phut thi cung mien."""
        now = T0 + 7200
        self._seed_slow_marker(now - 3600)
        self._write_bao_cao(PARENT, now - 600)
        own = [_parent_item()]
        all_tasks = own + [_child_item("t-0000000000c1", now - 7200)]
        self._check(own, now, all_tasks)
        self.assertEqual(self.fired, [])
        self.assertEqual(self._slow_first_seen(), {})

    def test_parent_alerts_when_bao_cao_stale(self):
        """Bao-cao cu hon 60 phut + viec con cu: alert keu."""
        now = T0 + 7200
        self._write_bao_cao(PARENT, now - 3700)
        own = [_parent_item()]
        all_tasks = own + [_child_item("t-0000000000c1", now - 7200)]
        self._check(own, now, all_tasks)
        self.assertEqual(self.fired, [])
        self._check(own, now + 301, all_tasks)
        self.assertEqual(len(self.fired), 1)

    def test_cancelled_child_does_not_count(self):
        """Viec con duy nhat bi huy (moi cap nhat 60 giay truoc)
        khong phai tien trien: alert van keu."""
        now = T0 + 7200
        own = [_parent_item()]
        all_tasks = own + [_child_item("t-0000000000c1", now - 60,
                                       status="huy")]
        self._check(own, now, all_tasks)
        self.assertEqual(self.fired, [])
        self._check(own, now + 301, all_tasks)
        self.assertEqual(len(self.fired), 1)

    def test_reported_assignee_never_alerts(self):
        """Assignee da co ten trong reported_by thi khong alert
        (luat cu, giu nguyen) — ke ca khi la viec me khong tien
        trien."""
        now = T0 + 7200
        own = [_parent_item()]
        own[0]["record"]["reported_by"] = [ME]
        all_tasks = own + [_child_item("t-0000000000c1", now - 7200)]
        self._check(own, now, all_tasks)
        self._check(own, now + 3600, all_tasks)
        self.assertEqual(self.fired, [])

    def test_all_tasks_none_falls_back_to_own(self):
        """Khong truyen all_tasks: ham dung danh sach own (tuong
        thich ham cu) — viec con trong own van mien duoc viec me.
        (Viec con o day da bao xong nen ban than no khong keu.)"""
        now = T0 + 7200
        child = _child_item("t-0000000000c1", now - 60)
        child["record"]["assigned_to"] = [ME]
        child["record"]["reported_by"] = [ME]
        own = [_parent_item(), child]
        self._check(own, now)
        self._check(own, now + 3600)
        self.assertEqual(self.fired, [])


if __name__ == "__main__":
    unittest.main()
