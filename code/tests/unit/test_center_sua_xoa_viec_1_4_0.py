#!/usr/bin/env python3
"""Test sua/xoa viec 1.4.0 (thiet ke sua-xoa-viec-toa-soan-07-12):
update_task / delete_task / restore_task / hard_delete_task,
get_feed + rebuild 4 kind moi, archive loai tru da-xoa, FINAL lock,
B5 (dispatcher/overdue/UI), N3, receiver 3 route, UI form.

unittest, stdlib-only. Khong secret that.
"""

import hashlib
import ipaddress
import json
import re
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "muse-side"))
sys.path.insert(0, str(REPO_ROOT))

from pc.center import center_store as store_mod  # noqa: E402
from pc.center import toa_soan_reader as reader  # noqa: E402
from pc.sync_receiver import receiver_main as receiver  # noqa: E402
from pc.ui import ui_app, ui_auth, ui_pages  # noqa: E402
import center_dispatcher  # noqa: E402
import center_overdue  # noqa: E402

DUE_FUT = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
DUE_FUT2 = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
DUE_FUT3 = (datetime.now(timezone.utc) + timedelta(days=4)).isoformat()
DUE_PAST = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
SLUG = "nguoi-giu-den"
TITLE = "Người giữ đèn ở bến sông"
CHAPTER_TEXT = "Người giữ đèn ở bến sông\n\nChương một.\n\nĐèn sáng."
PASSWORD = "mat-khau-thu-140"  # mat khau GIA chi dung trong test


def _future(days=2):
    return (datetime.now(timezone.utc)
            + timedelta(days=days)).isoformat()


def _accounts(root, names=("muse-chinh", "muse-phu", "muse-1996",
                           "muse-1992-a", "muse-buikhatnhu", "muse-ba")):
    (root / "ui-config").mkdir(parents=True, exist_ok=True)
    data = {"accounts": {
        name: {"display_name": name, "center_participating": True}
        for name in names}}
    (root / "ui-config" / "accounts.json").write_text(
        json.dumps(data), encoding="utf-8")
    (root / "secrets").mkdir(parents=True, exist_ok=True)
    for name in names:
        (root / "secrets" / ("center-%s.fetch_secret" % name)).write_text(
            "TEST-FAKE-FETCH-%s\n" % name.upper())
        (root / "secrets" / ("center-%s.push_secret" % name)).write_text(
            "TEST-FAKE-PUSH-%s\n" % name.upper())


class StoreFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        _accounts(self.root)
        self.store = store_mod.CenterStore(self.root)
        self.counter = 0

    def _key(self):
        self.counter += 1
        return "ck-%d" % self.counter

    def _task(self, caller="muse-chinh", title="Viec thu",
              assigned="muse-phu", due=None, leader=None, parent=None):
        if due is None:
            # Viec con mac dinh han som hon me (tranh lech micro-giay
            # khi tao me/con lien nhau lam vo rang buoc han).
            due = _future(1) if parent else _future(2)
        task, _dup = self.store.create_task(
            caller, title, "Noi dung viec", "nghien-cuu", assigned,
            due, self._key(),
            leader_account=leader, parent_task_id=parent)
        return task

    def _err(self, fn):
        with self.assertRaises(store_mod.CenterError) as ctx:
            fn()
        return ctx.exception

    def _to_reported(self, task_id, prefix="st"):
        self.store.change_status(task_id, "da-nhan", "muse-phu",
                                 "assigned_to", None, prefix + "-1")
        self.store.change_status(task_id, "dang-lam", "muse-phu",
                                 "assigned_to", None, prefix + "-2")
        self.store.change_status(task_id, "da-bao-xong", "muse-phu",
                                 "assigned_to", None, prefix + "-3")


class TestUpdateTask(StoreFixture):
    def test_update_title_body_due_ok(self):
        task = self._task()
        updated, dup = self.store.update_task(
            task["task_id"], "muse-chinh", "assigned_from",
            {"title": "Viec thu sua", "body": "Noi dung moi",
             "due_at": DUE_FUT2}, note="sua typo", client_key="ck-u1")
        self.assertFalse(dup)
        self.assertEqual(updated["title"], "Viec thu sua")
        self.assertEqual(updated["due_at"], DUE_FUT2)
        entry = updated["history"][-1]
        self.assertEqual(entry["action"], "sua-viec")
        self.assertEqual(entry["changes"]["title"]["old"], "Viec thu")
        kinds = [row["kind"] for row in self.store.read_events()]
        self.assertIn("task_updated", kinds)

    def test_update_permission_matrix(self):
        task = self._task()
        # owner OK
        updated, _ = self.store.update_task(
            task["task_id"], "owner", "owner", {"title": "T2"},
            client_key="ck-o1")
        self.assertEqual(updated["title"], "T2")
        # assigned_to -> 403 not_allowed_to_edit
        exc = self._err(lambda: self.store.update_task(
            task["task_id"], "muse-phu", "assigned_to", {"title": "T3"},
            client_key="ck-o2"))
        self.assertEqual((exc.http_status, exc.error, exc.code),
                         (403, "forbidden", "not_allowed_to_edit"))
        # vai khong hop le -> 403
        exc = self._err(lambda: self.store.update_task(
            task["task_id"], "muse-ngoai", "nguoi-la", {"title": "T3"},
            client_key="ck-o3"))
        self.assertEqual(exc.http_status, 403)

    def test_update_replay_same_key_duplicate(self):
        task = self._task()
        self.store.update_task(task["task_id"], "muse-chinh",
                               "assigned_from", {"title": "T2"},
                               client_key="ck-u1")
        before = len(self.store.read_events())
        again, dup = self.store.update_task(
            task["task_id"], "muse-chinh", "assigned_from",
            {"title": "T2"}, client_key="ck-u1")
        self.assertTrue(dup)
        self.assertEqual(len(self.store.read_events()), before)
        exc = self._err(lambda: self.store.update_task(
            task["task_id"], "muse-chinh", "assigned_from",
            {"title": "T3"}, client_key="ck-u1"))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "client_key_conflict"))

    def test_update_generation_gc_e01(self):
        # Sua cu, bi tra lai, gui lai dung yeu cau cu + cung key
        # -> xu ly nhu yeu cau MOI (khong dedupe), theo GC-E01.
        task = self._task()
        self.store.update_task(task["task_id"], "muse-chinh",
                               "assigned_from", {"title": "T2"},
                               client_key="ck-g1")
        self._to_reported(task["task_id"])
        self.store.change_status(task["task_id"], "dang-lam",
                                 "muse-chinh", "assigned_from",
                                 "tra lai", "ck-ret")
        again, dup = self.store.update_task(
            task["task_id"], "muse-chinh", "assigned_from",
            {"title": "T2"}, client_key="ck-g1")
        self.assertFalse(dup)
        self.assertEqual(again["title"], "T2")

    def test_update_blocked_at_da_bao_xong(self):
        task = self._task()
        self._to_reported(task["task_id"])
        exc = self._err(lambda: self.store.update_task(
            task["task_id"], "muse-chinh", "assigned_from",
            {"title": "T2"}, client_key="ck-u9"))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "task_closed"))

    def test_update_due_rules(self):
        task = self._task()
        # han qua khu
        exc = self._err(lambda: self.store.update_task(
            task["task_id"], "muse-chinh", "assigned_from",
            {"due_at": DUE_PAST}, client_key="ck-d1"))
        self.assertEqual(exc.error, "due_in_past")
        # xoa han ve null
        exc = self._err(lambda: self.store.update_task(
            task["task_id"], "muse-chinh", "assigned_from",
            {"due_at": None}, client_key="ck-d2"))
        self.assertEqual(exc.error, "due_null_forbidden")

    def test_update_parent_child_due_rules(self):
        parent = self._task(caller="owner", title="Viec me",
                            assigned="muse-chinh", due=_future(3),
                            leader="muse-chinh")
        child = self._task(caller="muse-chinh", title="Viec con",
                           assigned="muse-phu", due=_future(2),
                           parent=parent["task_id"])
        # han con vuot han me
        exc = self._err(lambda: self.store.update_task(
            child["task_id"], "muse-chinh", "assigned_from",
            {"due_at": _future(5)}, client_key="ck-c1"))
        self.assertEqual(exc.error, "child_due_exceeds_parent")
        # han me som hon han con dang song
        exc = self._err(lambda: self.store.update_task(
            parent["task_id"], "owner", "owner",
            {"due_at": _future(1)}, client_key="ck-c2"))
        self.assertEqual(exc.error, "parent_due_before_child")
        # han me bang han con thi duoc
        due2 = _future(2)
        updated, _ = self.store.update_task(
            parent["task_id"], "owner", "owner",
            {"due_at": due2}, client_key="ck-c3")
        self.assertEqual(updated["due_at"], due2)

    def test_update_slug_immutable(self):
        parent = self._task(
            caller="owner",
            title="TOASOAN %s | %s" % (SLUG, TITLE),
            assigned="muse-chinh", leader="muse-chinh")
        # doi slug viec me
        exc = self._err(lambda: self.store.update_task(
            parent["task_id"], "owner", "owner",
            {"title": "TOASOAN truyen-khac | %s" % TITLE},
            note="doi ten", client_key="ck-s1"))
        self.assertEqual(exc.error, "slug_immutable")
        # doi ten sau | thi duoc (can note)
        updated, _ = self.store.update_task(
            parent["task_id"], "owner", "owner",
            {"title": "TOASOAN %s | Ten moi" % SLUG},
            note="doi ten truyen", client_key="ck-s2")
        self.assertEqual(updated["title"],
                         "TOASOAN %s | Ten moi" % SLUG)
        # sua title viec me khong co note -> 400
        exc = self._err(lambda: self.store.update_task(
            parent["task_id"], "owner", "owner",
            {"title": "TOASOAN %s | Ten moi 2" % SLUG},
            client_key="ck-s3"))
        self.assertEqual(exc.error, "note_required")
        # viec con chuong: doi so chuong -> slug_immutable
        child = self._task(
            caller="muse-chinh",
            title="TOASOAN %s C004 viet chuong 4" % SLUG,
            assigned="muse-phu", parent=parent["task_id"])
        exc = self._err(lambda: self.store.update_task(
            child["task_id"], "muse-chinh", "assigned_from",
            {"title": "TOASOAN %s C005 viet chuong 5" % SLUG},
            client_key="ck-s4"))
        self.assertEqual(exc.error, "slug_immutable")
        # doi ten tu do sau ma thi duoc
        updated, _ = self.store.update_task(
            child["task_id"], "muse-chinh", "assigned_from",
            {"title": "TOASOAN %s C004 viet lai chuong 4" % SLUG},
            client_key="ck-s5")
        self.assertIn("viet lai", updated["title"])
        # viec cong: doi ma cong -> slug_immutable
        gate = self._task(caller="owner",
                          title="TOASOAN %s CONG-A duyet" % SLUG,
                          assigned="muse-chinh")
        exc = self._err(lambda: self.store.update_task(
            gate["task_id"], "owner", "owner",
            {"title": "TOASOAN %s CONG-B duyet" % SLUG},
            client_key="ck-s6"))
        self.assertEqual(exc.error, "slug_immutable")

    def test_change_status_to_da_xoa_blocked(self):
        task = self._task()
        exc = self._err(lambda: self.store.change_status(
            task["task_id"], "da-xoa", "owner", "owner", None, "ck-x"))
        self.assertEqual((exc.http_status, exc.error),
                         (400, "bad_transition"))

    def test_set_task_due_single_path(self):
        # Duong cu qua update_task: da-bao-xong -> 409 task_closed
        task = self._task()
        self._to_reported(task["task_id"])
        exc = self._err(lambda: self.store.set_task_due(
            task["task_id"], _future(5), by="owner", allow_change=True))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "task_closed"))
        # Han con vuot han me qua duong cu -> 400
        parent = self._task(caller="owner", title="Viec me 2",
                            assigned="muse-chinh", due=_future(3),
                            leader="muse-chinh")
        child = self._task(caller="muse-chinh", title="Viec con 2",
                           assigned="muse-phu", due=_future(2),
                           parent=parent["task_id"])
        exc = self._err(lambda: self.store.set_task_due(
            child["task_id"], _future(5), by="owner",
            allow_change=True))
        self.assertEqual(exc.error, "child_due_exceeds_parent")
        # Dat han moi qua duong cu van duoc + ghi "Dat han"
        self.store.append_message(
            "owner", "hoi", None, None, "@muse-phu làm giúp.",
            msg_id="m-00000000001c", client_key="ck-due-9")
        fresh = self.store.get_task_by_source("m-00000000001c")
        self.assertIsNone(fresh["due_at"])
        due = _future(2)
        record = self.store.set_task_due(
            fresh["task_id"], due, by="owner")
        self.assertEqual(record["due_at"], due)
        self.assertTrue(any("Đặt hạn" in (e.get("note") or "")
                            for e in record["history"]))
        # allow_change=False ma da co han -> due_already_set
        exc = self._err(lambda: self.store.set_task_due(
            fresh["task_id"], _future(3), by="owner"))
        self.assertEqual(exc.error, "due_already_set")


class TestDeleteRestoreHardDelete(StoreFixture):
    def test_soft_delete_restore_hard_delete_flow(self):
        task = self._task()
        deleted, dup = self.store.delete_task(
            task["task_id"], "muse-chinh", "assigned_from",
            "sai noi dung", client_key="ck-d1")
        self.assertFalse(dup)
        self.assertEqual(deleted["status"], "da-xoa")
        self.assertEqual(deleted["status_before_delete"], "moi")
        self.assertEqual(deleted["deleted_by"], "muse-chinh")
        self.assertEqual(deleted["delete_reason"], "sai noi dung")
        self.assertEqual(deleted["history"][-1]["action"], "xoa-mem")
        # replay cung key -> duplicate
        again, dup = self.store.delete_task(
            task["task_id"], "muse-chinh", "assigned_from",
            "sai noi dung", client_key="ck-d1")
        self.assertTrue(dup)
        # xoa lan nua key khac -> already_deleted
        exc = self._err(lambda: self.store.delete_task(
            task["task_id"], "muse-chinh", "assigned_from",
            "sai noi dung", client_key="ck-d2"))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "already_deleted"))
        # khoi phuc ve moi
        restored, _ = self.store.restore_task(
            task["task_id"], "muse-chinh", "assigned_from", None,
            client_key="ck-r1")
        self.assertEqual(restored["status"], "moi")
        self.assertEqual(restored["history"][-1]["action"],
                         "khoi-phuc-viec")
        # xoa mem lai roi xoa han
        self.store.delete_task(task["task_id"], "muse-chinh",
                               "assigned_from", "xoa lai",
                               client_key="ck-d3")
        removed = self.store.hard_delete_task(
            task["task_id"], "owner", "owner")
        self.assertEqual(removed["task_id"], task["task_id"])
        self.assertIsNone(self.store.get_task(task["task_id"]))
        tombstones = [row for row in self.store.read_events()
                      if row.get("kind") == "task_hard_deleted"]
        self.assertEqual(len(tombstones), 1)
        self.assertEqual(tombstones[0]["record"]["title"], "Viec thu")
        self.assertEqual(tombstones[0]["record"]["deleted_by"], "owner")

    def test_delete_permission_matrix(self):
        task = self._task()
        exc = self._err(lambda: self.store.delete_task(
            task["task_id"], "muse-phu", "assigned_to", "ly do",
            client_key="ck-p1"))
        self.assertEqual((exc.http_status, exc.error, exc.code),
                         (403, "forbidden", "not_allowed_to_delete"))
        exc = self._err(lambda: self.store.restore_task(
            task["task_id"], "muse-phu", "assigned_to", None,
            client_key="ck-p2"))
        self.assertEqual(exc.code, "not_allowed_to_restore")
        exc = self._err(lambda: self.store.hard_delete_task(
            task["task_id"], "muse-chinh", "assigned_from"))
        self.assertEqual((exc.http_status, exc.code),
                         (403, "not_allowed_to_hard_delete"))
        # owner xoa mem duoc
        deleted, _ = self.store.delete_task(
            task["task_id"], "owner", "owner", "ly do",
            client_key="ck-p3")
        self.assertEqual(deleted["status"], "da-xoa")

    def test_delete_requires_reason(self):
        task = self._task()
        exc = self._err(lambda: self.store.delete_task(
            task["task_id"], "owner", "owner", "   ",
            client_key="ck-n1"))
        self.assertEqual(exc.error, "note_required")

    def test_delete_blocked_with_live_children(self):
        parent = self._task(caller="owner", title="Viec me",
                            assigned="muse-chinh",
                            leader="muse-chinh")
        child = self._task(caller="muse-chinh", title="Viec con",
                           assigned="muse-phu",
                           parent=parent["task_id"])
        exc = self._err(lambda: self.store.delete_task(
            parent["task_id"], "owner", "owner", "ly do",
            client_key="ck-h1"))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "has_live_children"))
        # huy viec con truoc thi xoa me duoc
        self.store.change_status(child["task_id"], "huy", "muse-chinh",
                                 "assigned_from", None, "ck-h2")
        deleted, _ = self.store.delete_task(
            parent["task_id"], "owner", "owner", "ly do",
            client_key="ck-h3")
        self.assertEqual(deleted["status"], "da-xoa")

    def test_delete_blocked_when_terminal(self):
        task = self._task()
        self._to_reported(task["task_id"])
        self.store.change_status(task["task_id"], "da-xac-nhan",
                                 "muse-chinh", "assigned_from", None,
                                 "ck-t1")
        exc = self._err(lambda: self.store.delete_task(
            task["task_id"], "owner", "owner", "ly do",
            client_key="ck-t2"))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "task_closed"))

    def test_hard_delete_requires_soft_first(self):
        task = self._task()
        exc = self._err(lambda: self.store.hard_delete_task(
            task["task_id"], "owner", "owner"))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "not_deleted"))
        # me con viec con (ke ca da-xoa) thi khong xoa han duoc
        parent = self._task(caller="owner", title="Viec me",
                            assigned="muse-chinh",
                            leader="muse-chinh")
        child = self._task(caller="muse-chinh", title="Viec con",
                           assigned="muse-phu",
                           parent=parent["task_id"])
        self.store.delete_task(child["task_id"], "muse-chinh",
                               "assigned_from", "ly do", client_key="k1")
        self.store.delete_task(parent["task_id"], "owner", "owner",
                               "ly do", client_key="k2")
        exc = self._err(lambda: self.store.hard_delete_task(
            parent["task_id"], "owner", "owner"))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "has_children"))
        self.store.hard_delete_task(child["task_id"], "owner", "owner")
        removed = self.store.hard_delete_task(
            parent["task_id"], "owner", "owner")
        self.assertEqual(removed["task_id"], parent["task_id"])

    def test_restore_orphan_child_404(self):
        parent = self._task(caller="owner", title="Viec me",
                            assigned="muse-chinh",
                            leader="muse-chinh")
        child = self._task(caller="muse-chinh", title="Viec con",
                           assigned="muse-phu",
                           parent=parent["task_id"])
        self.store.delete_task(child["task_id"], "muse-chinh",
                               "assigned_from", "ly do", client_key="k1")
        # xoa han me khoi snapshot bang tay (mo phong loi van hanh)
        tasks = self.store.list_tasks()
        del tasks[parent["task_id"]]
        from pc.center.center_store import _write_json_atomic
        _write_json_atomic(self.store.tasks_path,
                           {"version": 1, "tasks": tasks})
        exc = self._err(lambda: self.store.restore_task(
            child["task_id"], "muse-chinh", "assigned_from", None,
            client_key="k2"))
        self.assertEqual((exc.http_status, exc.error),
                         (404, "parent_task_not_found"))

    def test_restore_parent_while_children_deleted(self):
        parent = self._task(caller="owner", title="Viec me",
                            assigned="muse-chinh",
                            leader="muse-chinh")
        child = self._task(caller="muse-chinh", title="Viec con",
                           assigned="muse-phu",
                           parent=parent["task_id"])
        self.store.delete_task(child["task_id"], "muse-chinh",
                               "assigned_from", "ly do", client_key="k1")
        self.store.delete_task(parent["task_id"], "owner", "owner",
                               "ly do", client_key="k2")
        restored, _ = self.store.restore_task(
            parent["task_id"], "owner", "owner", None, client_key="k3")
        self.assertEqual(restored["status"], "moi")
        self.assertEqual(self.store.get_task(
            child["task_id"])["status"], "da-xoa")
        # khoi phuc con sau van duoc
        restored_child, _ = self.store.restore_task(
            child["task_id"], "muse-chinh", "assigned_from", None,
            client_key="k4")
        self.assertEqual(restored_child["status"], "moi")

    def test_restore_not_deleted_409(self):
        task = self._task()
        exc = self._err(lambda: self.store.restore_task(
            task["task_id"], "owner", "owner", None, client_key="k1"))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "not_deleted"))

    def test_recreate_hard_deleted_same_key_conflict_p2_2(self):
        # (07/12, P2-2) Tao lai viec da xoa han bang dung key cu:
        # khong tra ve ghost — cung noi dung cung 409 nhu khac
        # noi dung; key moi thi tao viec moi binh thuong.
        task, _ = self.store.create_task(
            "muse-chinh", "Viec ghost", "Noi dung", "nghien-cuu",
            ["muse-phu"], DUE_FUT, "ck-ghost1")
        self.store.delete_task(task["task_id"], "owner", "owner",
                               "xoa", client_key="ck-ghost2")
        self.store.hard_delete_task(task["task_id"], "owner", "owner")
        self.assertIsNone(self.store.get_task(task["task_id"]))
        exc = self._err(lambda: self.store.create_task(
            "muse-chinh", "Viec ghost", "Noi dung", "nghien-cuu",
            ["muse-phu"], DUE_FUT, "ck-ghost1"))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "client_key_conflict"))
        exc = self._err(lambda: self.store.create_task(
            "muse-chinh", "Viec ghost KHAC", "Noi dung", "nghien-cuu",
            ["muse-phu"], DUE_FUT, "ck-ghost1"))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "client_key_conflict"))
        fresh, dup = self.store.create_task(
            "muse-chinh", "Viec ghost", "Noi dung", "nghien-cuu",
            ["muse-phu"], DUE_FUT, "ck-ghost3")
        self.assertFalse(dup)
        self.assertNotEqual(fresh["task_id"], task["task_id"])
        self.assertIsNotNone(self.store.get_task(fresh["task_id"]))


class TestDedupeDeleteRestoreCycle(StoreFixture):
    """(07/12, P2-1) Dedupe delete/restore/update reset qua chu ky
    xoa -> khoi phuc; khong co chu ky thi replay van duplicate."""

    def _deleted_events(self, task_id, kind):
        return [row for row in self.store.read_events()
                if row.get("kind") == kind
                and row.get("task_id") == task_id]

    def test_delete_restore_delete_same_key_f2(self):
        task = self._task()
        deleted, dup = self.store.delete_task(
            task["task_id"], "owner", "owner", "ly do A",
            client_key="pb-i1")
        self.assertFalse(dup)
        self.assertEqual(deleted["status"], "da-xoa")
        self.store.restore_task(task["task_id"], "owner", "owner",
                                None, client_key="pb-i2")
        self.assertEqual(self.store.get_task(
            task["task_id"])["status"], "moi")
        again, dup = self.store.delete_task(
            task["task_id"], "owner", "owner", "ly do A",
            client_key="pb-i1")
        self.assertFalse(dup)
        self.assertEqual(again["status"], "da-xoa")
        self.assertEqual(len(self._deleted_events(
            task["task_id"], "task_deleted")), 2)

    def test_restore_delete_restore_same_key(self):
        task = self._task()
        self.store.delete_task(task["task_id"], "owner", "owner",
                               "ly do", client_key="pb-j1")
        restored, dup = self.store.restore_task(
            task["task_id"], "owner", "owner", "khoi phuc",
            client_key="pb-j2")
        self.assertFalse(dup)
        self.assertEqual(restored["status"], "moi")
        self.store.delete_task(task["task_id"], "owner", "owner",
                               "ly do 2", client_key="pb-j3")
        again, dup = self.store.restore_task(
            task["task_id"], "owner", "owner", "khoi phuc",
            client_key="pb-j2")
        self.assertFalse(dup)
        self.assertEqual(again["status"], "moi")
        self.assertEqual(len(self._deleted_events(
            task["task_id"], "task_restored")), 2)

    def test_update_after_delete_restore_cycle_same_key(self):
        task = self._task()
        self.store.update_task(task["task_id"], "muse-chinh",
                               "assigned_from", {"title": "T2"},
                               client_key="pb-k1")
        self.store.delete_task(task["task_id"], "owner", "owner",
                               "ly do", client_key="pb-k2")
        self.store.restore_task(task["task_id"], "owner", "owner",
                                None, client_key="pb-k3")
        # Doi sang T3 truoc, de replay k1 (T2) co thay doi that
        # va phai ghi event moi thay vi no-op.
        self.store.update_task(task["task_id"], "muse-chinh",
                               "assigned_from", {"title": "T3"},
                               client_key="pb-k4")
        again, dup = self.store.update_task(
            task["task_id"], "muse-chinh", "assigned_from",
            {"title": "T2"}, client_key="pb-k1")
        self.assertFalse(dup)
        self.assertEqual(again["title"], "T2")
        self.assertEqual(len(self._deleted_events(
            task["task_id"], "task_updated")), 3)

    def test_delete_replay_without_restore_still_duplicate(self):
        task = self._task()
        self.store.delete_task(task["task_id"], "owner", "owner",
                               "ly do A", client_key="pb-l1")
        again, dup = self.store.delete_task(
            task["task_id"], "owner", "owner", "ly do A",
            client_key="pb-l1")
        self.assertTrue(dup)
        self.assertEqual(again["status"], "da-xoa")
        self.assertEqual(len(self._deleted_events(
            task["task_id"], "task_deleted")), 1)

    def test_restore_replay_without_delete_still_duplicate(self):
        task = self._task()
        self.store.delete_task(task["task_id"], "owner", "owner",
                               "ly do", client_key="pb-m1")
        self.store.restore_task(task["task_id"], "owner", "owner",
                                "khoi phuc", client_key="pb-m2")
        again, dup = self.store.restore_task(
            task["task_id"], "owner", "owner", "khoi phuc",
            client_key="pb-m2")
        self.assertTrue(dup)
        self.assertEqual(again["status"], "moi")
        self.assertEqual(len(self._deleted_events(
            task["task_id"], "task_restored")), 1)


class TestFeedRebuildArchive(StoreFixture):
    def test_get_feed_maps_four_new_kinds(self):
        task = self._task()
        self.store.update_task(task["task_id"], "muse-chinh",
                               "assigned_from", {"title": "T2"},
                               client_key="ck-f1")
        self.store.delete_task(task["task_id"], "muse-chinh",
                               "assigned_from", "ly do",
                               client_key="ck-f2")
        self.store.restore_task(task["task_id"], "muse-chinh",
                                "assigned_from", None, client_key="ck-f3")
        self.store.delete_task(task["task_id"], "muse-chinh",
                               "assigned_from", "ly do",
                               client_key="ck-f4")
        self.store.hard_delete_task(task["task_id"], "owner", "owner")
        feed, _latest, _floor = self.store.get_feed(0)
        by_seq = {row["seq"]: row for row in feed}
        kinds = [row["kind"] for row in feed]
        self.assertIn("task", kinds)
        self.assertIn("task_archived", kinds)
        archived = [row for row in feed
                    if row["kind"] == "task_archived"]
        self.assertEqual(archived[-1]["task_id"], task["task_id"])
        # khong co kind la nao lot qua feed
        self.assertNotIn("task_updated", kinds)
        self.assertNotIn("task_hard_deleted", kinds)

    def test_rebuild_after_update_soft_hard_delete(self):
        task = self._task()
        self.store.update_task(task["task_id"], "muse-chinh",
                               "assigned_from", {"title": "T2"},
                               client_key="ck-f1")
        self.store.delete_task(task["task_id"], "muse-chinh",
                               "assigned_from", "ly do",
                               client_key="ck-f2")
        stats = self.store.rebuild_tasks_state()
        self.assertEqual(self.store.get_task(
            task["task_id"])["status"], "da-xoa")
        self.assertEqual(self.store.get_task(
            task["task_id"])["title"], "T2")
        self.store.hard_delete_task(task["task_id"], "owner", "owner")
        stats = self.store.rebuild_tasks_state()
        self.assertIsNone(self.store.get_task(task["task_id"]))
        self.assertEqual(stats["tasks"], 0)

    def test_archive_skips_da_xoa(self):
        task = self._task()
        self.store.delete_task(task["task_id"], "muse-chinh",
                               "assigned_from", "ly do",
                               client_key="ck-a1")
        other = self._task(title="Viec khac")
        self.store.change_status(other["task_id"], "huy", "muse-chinh",
                                 "assigned_from", None, "ck-a2")
        result = self.store.archive_terminal_tasks()
        self.assertEqual(result["tasks_archived"], 1)
        self.assertIsNotNone(self.store.get_task(task["task_id"]))
        self.assertEqual(self.store.get_task(
            task["task_id"])["status"], "da-xoa")
        # van khoi phuc duoc sau archive
        restored, _ = self.store.restore_task(
            task["task_id"], "muse-chinh", "assigned_from", None,
            client_key="ck-a3")
        self.assertEqual(restored["status"], "moi")


class _StoryHelper:
    """Dung chung cach dung truyen Toa soan (theo test_toa_soan_06_12)."""

    def _task2(self, caller, title, body, assigned, leader=None,
               parent=None):
        task, _dup = self.store.create_task(
            caller, title, body, "viet", assigned, DUE_FUT,
            self._key(), leader_account=leader,
            parent_task_id=parent)
        return task

    def _inject_parent(self, slug=SLUG, title=None):
        """Gieo truc tiep 1 viec me vao snapshot (khong qua
        create_task) — mo phong du lieu cu ton tai truoc khi co
        chan tao trung slug (08/12, N1)."""
        self.counter += 1
        task_id = "t-inject%012x" % self.counter
        now = datetime.now(timezone.utc).isoformat()
        task = {
            "schema_version": store_mod.TASK_SCHEMA_VERSION,
            "task_id": task_id,
            "title": "TOASOAN %s | %s" % (slug, title or TITLE),
            "body": "TONG-CHUONG: 2", "kind": "viet",
            "created_by": "owner", "assigned_from": "owner",
            "assigned_to": ["muse-chinh"], "reported_by": [],
            "refused_by": [], "source_msg_id": None,
            "status": "moi", "due_at": DUE_FUT,
            "created_at": now, "updated_at": now, "seen_at": None,
            "history": [], "client_key": "inject-%d" % self.counter,
            "leader_account": "muse-chinh", "parent_task_id": None,
        }
        with self.store._locked():
            tasks = self.store._read_tasks_locked()
            tasks[task_id] = task
            self.store._write_tasks_locked(tasks)
        return task

    def _status2(self, task, status, caller, role):
        self.store.change_status(task["task_id"], status, caller,
                                 role, "", self._key())

    def _confirm2(self, task, caller="muse-chinh"):
        assignee = task["assigned_to"][0]
        self._status2(task, "da-nhan", assignee, "assigned_to")
        self._status2(task, "dang-lam", assignee, "assigned_to")
        self._status2(task, "da-bao-xong", assignee, "assigned_to")
        self._status2(task, "da-xac-nhan", caller, "assigned_from")

    def _attach2(self, account, task_id, file_name, text):
        self.counter += 1
        meta = self.store.save_file(account, file_name,
                                    text.encode("utf-8"))
        self.store.append_message(
            account, "hoi", None, task_id, "Đính kèm %s" % file_name,
            "m-%012x" % self.counter, file_id=meta["file_id"])
        return meta

    def _gate(self, code):
        gate = self._task2("owner", "TOASOAN %s CONG-%s" % (SLUG, code),
                           "Duyệt", ["muse-chinh"])
        self._status2(gate, "da-nhan", "muse-chinh", "assigned_to")
        self._status2(gate, "dang-lam", "muse-chinh", "assigned_to")
        self._status2(gate, "da-bao-xong", "muse-chinh", "assigned_to")
        self._status2(gate, "da-xac-nhan", "owner", "owner")
        return gate

    def _story(self, slug=SLUG, ledger=True, gates=()):
        parent = self._task2(
            "owner", "TOASOAN %s | %s" % (slug, TITLE),
            "TONG-CHUONG: 2", ["muse-chinh"], leader="muse-chinh")
        chapter = self._task2(
            "muse-chinh", "TOASOAN %s C001 VIET" % slug, "Viết",
            ["muse-phu"], parent=parent["task_id"])
        self._attach2("muse-phu", chapter["task_id"],
                      "%s-chuong-001_v1_nhap.md" % slug, CHAPTER_TEXT)
        final = self._attach2("muse-chinh", chapter["task_id"],
                              "%s-chuong-001_FINAL.md" % slug,
                              CHAPTER_TEXT)
        for code in gates:
            self._gate(code)
        if ledger:
            sha = hashlib.sha256(
                CHAPTER_TEXT.encode("utf-8")).hexdigest()
            self._attach2(
                "muse-chinh", parent["task_id"],
                "%s-MA-BAM-FINAL.md" % slug,
                "CHUONG 001 | %s | %s | %s | 2026-12-06T22:00:00+07:00"
                " | muse-chinh"
                % (final["file_id"], final["file_name"], sha))
        return parent, chapter, final


class TestFinalLock(StoreFixture, _StoryHelper):
    def test_final_locked_by_ledger_blocks_all_delete_paths(self):
        parent, chapter, _final = self._story()
        # co-final-chua-khoa: co FINAL trong so, cong C chua qua
        exc = self._err(lambda: self.store.delete_task(
            chapter["task_id"], "owner", "owner", "ly do",
            client_key="ck-fl1"))
        self.assertEqual((exc.http_status, exc.error),
                         (403, "final_locked"))
        # viec me con viec con dang song -> phai xu ly con truoc
        # (uu tien has_live_children truoc FINAL)
        exc = self._err(lambda: self.store.delete_task(
            parent["task_id"], "owner", "owner", "ly do",
            client_key="ck-fl2"))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "has_live_children"))
        # huy viec con xong thi viec me bi chan boi FINAL
        self.store.change_status(chapter["task_id"], "huy",
                                 "muse-chinh", "assigned_from", None,
                                 "ck-fl3")
        exc = self._err(lambda: self.store.delete_task(
            parent["task_id"], "owner", "owner", "ly do",
            client_key="ck-fl4"))
        self.assertEqual((exc.http_status, exc.error),
                         (403, "final_locked"))
        # xoa han khi chua xoa mem -> not_deleted
        exc = self._err(lambda: self.store.hard_delete_task(
            chapter["task_id"], "owner", "owner"))
        self.assertEqual(exc.error, "not_deleted")

    def test_final_locked_by_gate_c(self):
        parent, chapter, _final = self._story(ledger=False,
                                              gates=("A", "B", "C"))
        view = reader.build_story_view(
            self.store.toa_soan_snapshot(), SLUG)
        self.assertTrue(view["gate_passed"]["C"])
        exc = self._err(lambda: self.store.delete_task(
            chapter["task_id"], "owner", "owner", "ly do",
            client_key="ck-fl2"))
        self.assertEqual((exc.http_status, exc.error),
                         (403, "final_locked"))

    def test_final_lock_is_per_story_n1(self):
        # Truyen A co FINAL trong so -> bi chan; truyen B khong co
        # FINAL -> khong bi chan, du tap locked_file_ids toan cuc
        # khong rong.
        parent_a, chapter_a, _fa = self._story(slug="truyen-a")
        parent_b, chapter_b, _fb = self._story(slug="truyen-b",
                                               ledger=False)
        self.assertTrue(reader.locked_file_ids(
            self.store.toa_soan_snapshot()))
        exc = self._err(lambda: self.store.delete_task(
            chapter_a["task_id"], "owner", "owner", "ly do",
            client_key="ck-n1a"))
        self.assertEqual(exc.error, "final_locked")
        self.store.change_status(chapter_a["task_id"], "huy",
                                 "muse-chinh", "assigned_from", None,
                                 "ck-n1c")
        exc = self._err(lambda: self.store.delete_task(
            parent_a["task_id"], "owner", "owner", "ly do",
            client_key="ck-n1d"))
        self.assertEqual(exc.error, "final_locked")
        deleted, _ = self.store.delete_task(
            chapter_b["task_id"], "muse-chinh", "assigned_from",
            "ly do", client_key="ck-n1b")
        self.assertEqual(deleted["status"], "da-xoa")

    def test_delete_non_story_task_ok(self):
        task = self._task()
        deleted, _ = self.store.delete_task(
            task["task_id"], "owner", "owner", "ly do",
            client_key="ck-ns1")
        self.assertEqual(deleted["status"], "da-xoa")

    def _unrecognized_story(self, slug="truyen-x", ledger=True):
        """Truyen co viec me do tai khoan khong phai owner tao
        (qua receiver) -> _analyze xep vao unrecognized."""
        parent = self._task2(
            "muse-chinh", "TOASOAN %s | Truyen X" % slug,
            "TONG-CHUONG: 2", ["muse-phu"], leader="muse-phu")
        chapter = self._task2(
            "muse-phu", "TOASOAN %s C001 VIET" % slug, "Viet",
            ["muse-ba"], parent=parent["task_id"])
        final = None
        if ledger:
            final = self._attach2(
                "muse-phu", chapter["task_id"],
                "%s-chuong-001_FINAL.md" % slug, CHAPTER_TEXT)
            sha = hashlib.sha256(
                CHAPTER_TEXT.encode("utf-8")).hexdigest()
            self._attach2(
                "muse-chinh", parent["task_id"],
                "%s-MA-BAM-FINAL.md" % slug,
                "CHUONG 001 | %s | %s | %s | 2026-12-06T22:00:00+07:00"
                " | muse-chinh"
                % (final["file_id"], final["file_name"], sha))
        return parent, chapter, final

    def test_final_locked_unrecognized_parent_via_receiver_p1_1(self):
        # (07/12, P1-1) Viec me tao qua receiver boi tai khoan
        # khong phai owner + so FINAL -> xoa chuong va xoa me
        # deu 403, khong phai coi nhu truyen thuong.
        parent, chapter, _final = self._unrecognized_story()
        stories, unrec = reader._analyze(
            self.store.toa_soan_snapshot())
        self.assertNotIn("truyen-x", stories)
        self.assertTrue(any(
            item.get("task_id") == parent["task_id"]
            for item in unrec))
        exc = self._err(lambda: self.store.delete_task(
            chapter["task_id"], "owner", "owner", "ly do",
            client_key="ck-u1a"))
        self.assertEqual((exc.http_status, exc.error),
                         (403, "final_locked"))
        self.assertEqual(exc.detail.get("lock_reason"),
                         "final_locked_unrecognized")
        self.assertEqual(self.store.get_task(
            chapter["task_id"])["status"], "moi")
        # Viec me con viec con dang song -> has_live_children
        # duoc kiem truoc FINAL (giong truyen chuan); huy chuong
        # xong thi viec me bi chan boi FINAL.
        self.store.change_status(chapter["task_id"], "huy",
                                 "muse-phu", "assigned_from", None,
                                 "ck-u1c")
        exc = self._err(lambda: self.store.delete_task(
            parent["task_id"], "owner", "owner", "ly do",
            client_key="ck-u1b"))
        self.assertEqual((exc.http_status, exc.error),
                         (403, "final_locked"))
        self.assertEqual(exc.detail.get("lock_reason"),
                         "final_locked_unrecognized")
        # xoa han cung bi chan boi cung vi ngu (kiem truc tiep
        # helper vi duong xoa han chi toi duoc khi viec da da-xoa).
        blocked, reason = self.store._toa_soan_final_blocked_locked(
            self.store.get_task(parent["task_id"]),
            self.store.list_tasks())
        self.assertTrue(blocked)
        self.assertEqual(reason, "final_locked_unrecognized")

    def test_final_locked_duplicate_slug_parents_p1_1(self):
        # (07/12, P1-1) 2 viec me cung slug co FINAL -> ca 2
        # deu 403 (ca viec me khong co file cua rieng no, vi
        # bang chung FINAL tinh theo slug).
        parent_a, chapter_a, _fa = self._story(slug="truyen-x")
        # (08/12, N1) Viec me thu 2 gieo truc tiep vao snapshot:
        # create_task nay da chan tao trung slug live (409).
        parent_b = self._inject_parent("truyen-x", "Truyen X")
        stories, _u = reader._analyze(
            self.store.toa_soan_snapshot())
        self.assertNotIn("truyen-x", stories)
        exc = self._err(lambda: self.store.delete_task(
            chapter_a["task_id"], "owner", "owner", "ly do",
            client_key="ck-u2a"))
        self.assertEqual((exc.http_status, exc.error),
                         (403, "final_locked"))
        exc = self._err(lambda: self.store.delete_task(
            parent_b["task_id"], "owner", "owner", "ly do",
            client_key="ck-u2b"))
        self.assertEqual((exc.http_status, exc.error),
                         (403, "final_locked"))
        self.assertEqual(exc.detail.get("lock_reason"),
                         "final_locked_unrecognized")
        # huy chuong xong thi viec me A cung bi chan
        self.store.change_status(chapter_a["task_id"], "huy",
                                 "muse-chinh", "assigned_from", None,
                                 "ck-u2c")
        exc = self._err(lambda: self.store.delete_task(
            parent_a["task_id"], "owner", "owner", "ly do",
            client_key="ck-u2d"))
        self.assertEqual((exc.http_status, exc.error),
                         (403, "final_locked"))

    def test_unrecognized_without_final_boundaries_p1_1(self):
        # Ran gioi fail-closed: viec chuong khong duoc nhan dien
        # nhung KHONG co bang chung FINAL thi van xoa duoc (don
        # dep viec dat ten sai); viec me khong duoc nhan dien thi
        # chan luon du khong co FINAL (khong xac minh duoc truyen).
        parent, chapter, _final = self._unrecognized_story(
            ledger=False)
        deleted, _ = self.store.delete_task(
            chapter["task_id"], "owner", "owner", "ly do",
            client_key="ck-u3a")
        self.assertEqual(deleted["status"], "da-xoa")
        exc = self._err(lambda: self.store.delete_task(
            parent["task_id"], "owner", "owner", "ly do",
            client_key="ck-u3b"))
        self.assertEqual((exc.http_status, exc.error),
                         (403, "final_locked"))
        self.assertEqual(exc.detail.get("lock_reason"),
                         "final_locked_unrecognized")


class TestRestoreSkipsFinalWhenDaXoaPB2_3(StoreFixture,
                                          _StoryHelper):
    """(08/12, PB2-3, phuong an (A) chu nhan chot 09:39) Vie c
    da-xoa ma bang chung FINAL xuat hien SAU khi xoa mem thi
    khoi phuc duoc (restore_task bo qua kiem FINAL khi viec
    dang da-xoa); xoa han van bi chan 403 nhu cu."""

    def _deleted_chapter_then_final(self, slug="truyen-y"):
        """Xoa mem chuong khi chua co FINAL, roi gan file
        *_FINAL.md + so MA-BAM-FINAL.md (mo phong probe R3
        phan bien dot 2)."""
        parent = self._task2(
            "muse-chinh", "TOASOAN %s | Truyen Y" % slug,
            "TONG-CHUONG: 2", ["muse-phu"], leader="muse-phu")
        chapter = self._task2(
            "muse-phu", "TOASOAN %s C001 VIET" % slug, "Viet",
            ["muse-ba"], parent=parent["task_id"])
        deleted, _ = self.store.delete_task(
            chapter["task_id"], "owner", "owner", "xoa truoc",
            client_key="pb23-del")
        self.assertEqual(deleted["status"], "da-xoa")
        final = self._attach2(
            "muse-phu", chapter["task_id"],
            "%s-chuong-001_FINAL.md" % slug, CHAPTER_TEXT)
        sha = hashlib.sha256(
            CHAPTER_TEXT.encode("utf-8")).hexdigest()
        self._attach2(
            "muse-chinh", parent["task_id"],
            "%s-MA-BAM-FINAL.md" % slug,
            "CHUONG 001 | %s | %s | %s | 2026-12-06T22:00:00+07:00"
            " | muse-chinh"
            % (final["file_id"], final["file_name"], sha))
        return parent, chapter

    def test_restore_da_xoa_after_final_appears_ok(self):
        _parent, chapter = self._deleted_chapter_then_final()
        restored, dup = self.store.restore_task(
            chapter["task_id"], "owner", "owner",
            client_key="pb23-res")
        self.assertFalse(dup)
        self.assertEqual(restored["status"], "moi")
        self.assertEqual(
            self.store.get_task(chapter["task_id"])["status"],
            "moi")

    def test_hard_delete_da_xoa_after_final_still_403(self):
        _parent, chapter = self._deleted_chapter_then_final()
        exc = self._err(lambda: self.store.hard_delete_task(
            chapter["task_id"], "owner", "owner"))
        self.assertEqual((exc.http_status, exc.error),
                         (403, "final_locked"))
        self.assertEqual(
            self.store.get_task(chapter["task_id"])["status"],
            "da-xoa")

    def test_restore_then_delete_blocked_by_final_again(self):
        # Sau khi khoi phuc, viec da song lai nen xoa mem lai
        # bi chan FINAL nhu cu (kiem FINAL o delete_task
        # khong doi) — khoi phuc khong phai la cach lach khoa.
        _parent, chapter = self._deleted_chapter_then_final()
        self.store.restore_task(
            chapter["task_id"], "owner", "owner",
            client_key="pb23-res2")
        exc = self._err(lambda: self.store.delete_task(
            chapter["task_id"], "owner", "owner", "xoa lai",
            client_key="pb23-del2"))
        self.assertEqual((exc.http_status, exc.error),
                         (403, "final_locked"))


class TestReaderDaXoa(StoreFixture, _StoryHelper):
    def test_gate_and_chapter_ignore_da_xoa(self):
        parent, chapter, _final = self._story(ledger=False)
        gate = self._task2("owner", "TOASOAN %s CONG-A" % SLUG,
                           "Duyệt", ["muse-chinh"])
        self.store.delete_task(gate["task_id"], "owner", "owner",
                               "ly do", client_key="ck-rd1")
        view = reader.build_story_view(
            self.store.toa_soan_snapshot(), SLUG)
        self.assertEqual(view["gates"]["A"]["state"], "da-huy")
        self.assertFalse(view["gate_passed"]["A"])
        # chuong C002 (khong co file) bi xoa mem -> viec-bi-xoa,
        # khong phai viec-bi-huy
        chapter2 = self._task2(
            "muse-chinh", "TOASOAN %s C002 VIET" % SLUG, "Viết",
            ["muse-phu"], parent=parent["task_id"])
        self.store.delete_task(chapter2["task_id"], "muse-chinh",
                               "assigned_from", "ly do",
                               client_key="ck-rd2")
        view = reader.build_story_view(
            self.store.toa_soan_snapshot(), SLUG)
        self.assertEqual(view["chapters"][1]["status_key"],
                         "viec-bi-xoa")

    def test_check_results_ignore_da_xoa(self):
        parent = self._task2(
            "owner", "TOASOAN %s | %s" % (SLUG, TITLE),
            "TONG-CHUONG: 2", ["muse-chinh"], leader="muse-chinh")
        check = self._task2(
            "muse-chinh", "TOASOAN %s KIEM-LO-C001-C001" % SLUG,
            "Kiểm lô", ["muse-ba"], parent=parent["task_id"])
        self.counter += 1
        self.store.append_message(
            "muse-ba", "hoi", None, check["task_id"],
            "KET-QUA-KIEM: DAT", "m-%012x" % self.counter)
        snapshot = self.store.toa_soan_snapshot()
        stories, _u = reader._analyze(snapshot)
        result, _c, _e, _w, _l = reader._check_results(
            stories[SLUG], 1)
        self.assertEqual(result, "DAT")
        self.store.delete_task(check["task_id"], "muse-chinh",
                               "assigned_from", "ly do",
                               client_key="ck-rd3")
        snapshot = self.store.toa_soan_snapshot()
        stories, _u = reader._analyze(snapshot)
        result, _c, _e, _w, _l = reader._check_results(
            stories[SLUG], 1)
        self.assertIsNone(result)


class TestB5DispatcherOverdue(unittest.TestCase):
    def test_terminal_tuples_include_da_xoa(self):
        self.assertIn("da-xoa", center_dispatcher.TERMINAL_STATUSES)
        self.assertIn("da-xoa", center_overdue.TERMINAL_STATUSES)
        self.assertIn("da-xoa", reader.TERMINAL_STATUSES)
        self.assertIn("da-xoa", store_mod.TERMINAL_STATUSES)
        self.assertIn("da-xoa", ui_pages.CENTER_TERMINAL_STATUSES)
        self.assertIn("da-xoa",
                      ui_pages.CENTER_TASK_STATUS_LABELS)
        self.assertEqual(ui_pages.CENTER_TASK_STATUS_LABELS["da-xoa"],
                         "Đã xóa")

    def test_sync_terminal_states_da_xoa(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            items = [{"task_id": "t-abcdef000001",
                      "record": {"task_id": "t-abcdef000001",
                                 "assigned_to": ["muse-phu"],
                                 "status": "da-xoa"}},
                     {"task_id": "t-abcdef000002",
                      "record": {"task_id": "t-abcdef000002",
                                 "assigned_to": ["muse-phu"],
                                 "status": "dang-lam"}}]
            logs = []
            synced = center_dispatcher._sync_terminal_states(
                root, "muse-phu", items, logs.append)
            self.assertEqual(synced, 1)
            # ledger ghi cancelled cho viec da-xoa
            import center_ledger
            entries = center_ledger.entries_for(
                root, "muse-phu", "t-abcdef000001")
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["stage"], "cancelled")

    def test_latest_child_update_excludes_da_xoa(self):
        items = [
            {"record": {"parent_task_id": "t-parent000001",
                        "status": "da-xoa",
                        "updated_at": "2026-12-07T10:00:00+07:00"}},
            {"record": {"parent_task_id": "t-parent000001",
                        "status": "dang-lam",
                        "updated_at": "2026-12-07T09:00:00+07:00"}}]
        epoch = center_dispatcher._latest_child_update_epoch(
            items, "t-parent000001")
        from datetime import datetime as _dt
        expected = _dt(2026, 12, 7, 9, 0,
                       tzinfo=timezone(timedelta(hours=7))).timestamp()
        self.assertEqual(epoch, expected)

    def test_overdue_scan_skips_da_xoa(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for task_id, status in (
                    ("t-abcdef000001", "da-xoa"),
                    ("t-abcdef000002", "moi")):
                record = {
                    "schema_version": 1, "task_id": task_id,
                    "title": "Viec thu", "body": "Noi dung viec",
                    "kind": "nghien-cuu", "created_by": "owner",
                    "assigned_from": "owner",
                    "assigned_to": ["muse-phu"], "status": status,
                    # Han co dinh trong qua khu so voi moc now gia
                    # (2026-11-19): khong dung DUE_PAST tinh theo
                    # gio chay that.
                    "due_at": "2026-11-01T10:00:00+07:00",
                    "created_at": "2026-12-01T10:00:00+07:00",
                    "updated_at": "2026-12-01T10:00:00+07:00",
                    "seen_at": None, "history": []}
                path = root / "center_tasks" / ("%s.json" % task_id)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(
                    {"seq": 1, "task_id": task_id, "record": record}),
                    encoding="utf-8")
            notified = []
            logs = []
            summary = center_overdue.scan(
                root, account_id="muse-phu",
                now=1795057200.0, notify_fn=notified.append,
                log_fn=logs.append,
                alert_fn=lambda *a: None)
            self.assertEqual(summary["checked"], 1)
            self.assertEqual(summary["overdue"], 1)
            self.assertEqual(notified[0]["task_id"], "t-abcdef000002")

    def test_center_task_overdue_false_for_da_xoa(self):
        task = {"status": "da-xoa", "due_at": DUE_PAST}
        self.assertFalse(ui_pages._center_task_overdue(
            task, 1795057200.0))


class TestUiPagesDaXoa(unittest.TestCase):
    def _task(self, status="moi", title="Viec thu"):
        return {"task_id": "t-abcdef000001", "title": title,
                "body": "Noi dung", "kind": "nghien-cuu",
                "assigned_from": "owner",
                "assigned_to": ["muse-phu"], "status": status,
                "due_at": DUE_FUT, "created_at": DUE_FUT,
                "updated_at": DUE_FUT, "seen_at": None,
                "history": [], "reported_by": [], "refused_by": []}

    def test_detail_live_task_has_edit_and_delete_forms(self):
        html = ui_pages.center_task_detail_html(
            self._task(), [], {"muse-phu": "Muse phu"}, "csrf-test",
            [("muse-phu", "Muse phu")], 1795057200.0)
        self.assertIn("/update", html)
        self.assertIn("Sửa việc", html)
        self.assertIn("/delete", html)
        self.assertIn("Xóa việc", html)
        self.assertNotIn("Khôi phục việc", html)

    def test_detail_deleted_task_has_restore_and_hard_delete(self):
        html = ui_pages.center_task_detail_html(
            self._task(status="da-xoa"), [], {"muse-phu": "Muse phu"},
            "csrf-test", [("muse-phu", "Muse phu")], 1795057200.0)
        self.assertIn("Khôi phục việc", html)
        self.assertIn("/hard-delete", html)
        self.assertNotIn("Quá hạn", html)
        self.assertNotIn("Đổi hạn", html)

    def test_hard_delete_confirm_page(self):
        task = self._task(status="da-xoa")
        task["status_before_delete"] = "dang-lam"
        html = ui_pages.center_task_hard_delete_confirm_html(
            task, "csrf-test", 0, 2)
        self.assertIn("Xóa hẳn", html)
        self.assertIn("t-abcdef000001", html)
        self.assertIn('name="confirm"', html)
        self.assertIn('name="task_id_confirm"', html)
        self.assertIn("KHÔNG bị xóa theo", html)

    def test_filter_bar_has_deleted_option(self):
        html = ui_pages.center_filter_bar_html(
            {}, [("muse-phu", "Muse phu")])
        self.assertIn('value="da-xoa"', html)
        self.assertIn("Đã xóa", html)


if __name__ == "__main__":
    unittest.main()


# --- Receiver HTTP (3 route moi) --------------------------------------

FETCH_CHINH = "TEST-FAKE-CENTER-FETCH-CHINH"
PUSH_CHINH = "TEST-FAKE-CENTER-PUSH-CHINH"
FETCH_PHU = "TEST-FAKE-CENTER-FETCH-PHU"
PUSH_PHU = "TEST-FAKE-CENTER-PUSH-PHU"


def _build_rc_root(tmp):
    root = Path(tmp)
    (root / "secrets").mkdir(parents=True)
    (root / "ui-config").mkdir(parents=True)
    (root / "data" / "bot-a").mkdir(parents=True)
    (root / "registry.json").write_text(json.dumps({
        "version": 1,
        "bots": {"bot-a": {"bot_id": "bot-a", "platform": "zalo"}}}))
    (root / "secrets" / "bot-a.sync_secret").write_text(
        "TEST-FAKE-SYNC-BOT-A\n")
    (root / "ui-config" / "accounts.json").write_text(json.dumps({
        "accounts": {
            "muse-chinh": {"display_name": "Muse chinh",
                           "center_participating": True},
            "muse-phu": {"display_name": "Muse phu",
                         "center_participating": True},
            "muse-ngoai": {"display_name": "Ngoai",
                           "center_participating": False},
        }}))
    for name, fetch, push in (
            ("muse-chinh", FETCH_CHINH, PUSH_CHINH),
            ("muse-phu", FETCH_PHU, PUSH_PHU)):
        (root / "secrets" / ("center-%s.fetch_secret" % name)).write_text(
            fetch + "\n")
        (root / "secrets" / ("center-%s.push_secret" % name)).write_text(
            push + "\n")
    return root


def _serve_rc(make_server_fn):
    server = make_server_fn()
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever,
                              kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    return server, port, thread


def _http_rc(port, method, path, payload=None, secret=None):
    url = "http://127.0.0.1:%d%s" % (port, path)
    body = json.dumps(payload).encode("utf-8") \
        if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if secret is not None:
        headers["Authorization"] = "Bearer %s" % secret
    req = urllib.request.Request(url, data=body, headers=headers,
                                 method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        data = exc.read().decode("utf-8")
        try:
            parsed = json.loads(data)
        except ValueError:
            parsed = {"raw": data}
        return exc.code, parsed


class TestReceiverRoutes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = _build_rc_root(self.tmp.name)
        self.networks = [ipaddress.ip_network("127.0.0.0/8"),
                         ipaddress.ip_network("::1/128")]
        self.ctx = receiver.ReceiverContext(
            self.root, self.networks, log_fn=lambda msg: None, min_gap=0)
        self.server, self.port, self.thread = _serve_rc(
            lambda: receiver.make_server(self.ctx, "127.0.0.1", 0))
        self.addCleanup(self._stop)

    def _stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def _post(self, path, payload, secret=PUSH_CHINH):
        return _http_rc(self.port, "POST", path, payload, secret)

    def _create(self, client_key="ck-rc1"):
        status, body = self._post(
            "/v1/center/muse-chinh/tasks",
            {"title": "Viec thu", "body": "Noi dung viec",
             "kind": "nghien-cuu", "assigned_to": ["muse-phu"],
             "due_at": _future(2), "client_key": client_key})
        self.assertEqual(status, 200, body)
        return body["task_id"]

    def test_update_delete_restore_flow(self):
        task_id = self._create()
        status, body = self._post(
            "/v1/center/muse-chinh/tasks/%s/update" % task_id,
            {"title": "Viec thu sua", "client_key": "ck-rc-u1"})
        self.assertEqual(status, 200, body)
        self.assertFalse(body["duplicate"])
        status, body = self._post(
            "/v1/center/muse-chinh/tasks/%s/update" % task_id,
            {"title": "Viec thu sua", "client_key": "ck-rc-u1"})
        self.assertTrue(body["duplicate"])
        status, body = self._post(
            "/v1/center/muse-chinh/tasks/%s/delete" % task_id,
            {"reason": "sai noi dung", "client_key": "ck-rc-d1"})
        self.assertEqual((status, body["status"]), (200, "da-xoa"))
        status, body = self._post(
            "/v1/center/muse-chinh/tasks/%s/restore" % task_id,
            {"client_key": "ck-rc-r1"})
        self.assertEqual((status, body["status"]), (200, "moi"))

    def test_update_assigned_to_403(self):
        task_id = self._create()
        status, body = self._post(
            "/v1/center/muse-phu/tasks/%s/update" % task_id,
            {"title": "X", "client_key": "ck-rc-u2"},
            secret=PUSH_PHU)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "not_allowed_to_edit")
        status, body = self._post(
            "/v1/center/muse-phu/tasks/%s/delete" % task_id,
            {"reason": "x", "client_key": "ck-rc-d2"},
            secret=PUSH_PHU)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "not_allowed_to_delete")

    def test_unknown_action_404(self):
        task_id = self._create()
        status, body = self._post(
            "/v1/center/muse-chinh/tasks/%s/hard-delete" % task_id,
            {"client_key": "ck-rc-h1"})
        self.assertEqual(status, 404, body)

    def test_self_assigned_update_ok(self):
        # Viec tu giao cho chinh minh (assigned_from == assigned_to
        # sau khi owner chuyen tay ve nguoi giao): update/delete/
        # restore phai 200, khong 403.
        task_id = self._create()
        store = store_mod.CenterStore(self.root)
        store.reassign_task(task_id, ["muse-chinh"], by="owner")
        status, body = self._post(
            "/v1/center/muse-chinh/tasks/%s/update" % task_id,
            {"title": "Viec tu giao sua", "client_key": "ck-rc-s1"})
        self.assertEqual(status, 200, body)
        status, body = self._post(
            "/v1/center/muse-chinh/tasks/%s/delete" % task_id,
            {"reason": "ly do", "client_key": "ck-rc-s2"})
        self.assertEqual(status, 200, body)
        status, body = self._post(
            "/v1/center/muse-chinh/tasks/%s/restore" % task_id,
            {"client_key": "ck-rc-s3"})
        self.assertEqual(status, 200, body)

    def test_update_r6_blocked(self):
        task_id = self._create()
        status, body = self._post(
            "/v1/center/muse-chinh/tasks/%s/update" % task_id,
            {"title": "bot_token: 123456:ABCDEF1234567890abcdef",
             "client_key": "ck-rc-r6"})
        self.assertEqual(status, 400, body)
        self.assertEqual(body["error"], "blocked_secret_pattern")


# --- UI handler (form sua / xoa mem / khoi phuc / xoa han) -----------

class UiFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "config").mkdir()
        (self.root / "secrets").mkdir()
        (self.root / "data" / "bot-a").mkdir(parents=True)
        (self.root / "ui-config").mkdir()
        (self.root / "registry.json").write_text(
            json.dumps({"version": 1, "bots": {
                "bot-a": {"bot_id": "bot-a", "platform": "zalo",
                          "display_name": "Bot A", "enabled": True,
                          "paused": False, "awaiting_muse_sync": False,
                          "token_pending_verification": False}}}),
            encoding="utf-8")
        (self.root / "ui-config" / "accounts.json").write_text(
            json.dumps({"version": 1, "accounts": {
                "muse-chinh": {"display_name": "Muse chính",
                               "center_participating": True},
                "muse-phu": {"display_name": "Muse phụ",
                             "center_participating": True}}}),
            encoding="utf-8")
        hashed = ui_auth.hash_password(PASSWORD, n=2 ** 10, r=8, p=1)
        (self.root / "ui-config" / "password.hash").write_text(
            hashed + "\n", encoding="utf-8")
        self.app = ui_app.UiApp(
            self.root,
            unit_runner=lambda a, b: (0, ""),
            unit_status_fn=lambda bot_id: "active",
            tailscale_fn=lambda: {"up": True, "ip": "100.64.0.5"},
            log_fn=lambda bot_id, limit=50: ["log ok"],
            verify_fn=lambda p, u, t: (True, {"id": "1", "name": "Bot"}),
            gateway_status_fn=lambda: "active")
        self.store = store_mod.CenterStore(self.root)
        self.counter = 0

    def _key(self):
        self.counter += 1
        return "ck-ui-%d" % self.counter

    def request(self, method, path, form=None, headers=None, query=None,
                client_ip="127.0.0.1"):
        body = b""
        hdrs = dict(headers or {})
        if form is not None:
            body = urlencode(form).encode("utf-8")
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        return ui_app.Request(method, path, query=query or {},
                              headers=hdrs, body=body, client_ip=client_ip)

    def login(self):
        resp = self.app.handle(self.request("GET", "/login"))
        csrf = re.search(rb'name="login_csrf" value="([^"]+)"',
                         resp.body).group(1).decode()
        cookie = resp.headers["Set-Cookie"].split(";")[0]
        resp = self.app.handle(self.request(
            "POST", "/login",
            form={"password": PASSWORD, "login_csrf": csrf},
            headers={"Cookie": cookie}))
        self.assertEqual(resp.status, 302, resp.body[:200])
        session_cookie = resp.headers["Set-Cookie"].split(";")[0]
        resp = self.app.handle(self.request(
            "GET", "/", headers={"Cookie": session_cookie}))
        csrf_token = re.search(
            rb'name="csrf_token" value="([^"]+)"',
            resp.body).group(1).decode()
        return session_cookie, csrf_token

    def get(self, path, session_cookie, query=None):
        return self.app.handle(self.request(
            "GET", path, headers={"Cookie": session_cookie},
            query=query or {}))

    def post(self, path, session_cookie, csrf_token, form=None):
        payload = dict(form or {})
        payload["csrf_token"] = csrf_token
        return self.app.handle(self.request(
            "POST", path, form=payload,
            headers={"Cookie": session_cookie}))

    def _make_task(self):
        task, _ = self.store.create_task(
            "muse-chinh", "Viec thu", "Noi dung viec", "nghien-cuu",
            "muse-phu", _future(2), self._key())
        return task


class TestUiHandlers(UiFixture):
    def test_update_form_flow(self):
        task = self._make_task()
        cookie, csrf = self.login()
        resp = self.post("/center/tasks/%s/update" % task["task_id"],
                         cookie, csrf,
                         {"title": "Viec thu sua",
                          "body": "Noi dung moi",
                          "due_at": _future(3)[:16]})
        self.assertEqual(resp.status, 302, resp.body[:300])
        self.assertEqual(self.store.get_task(
            task["task_id"])["title"], "Viec thu sua")
        # form sua hien tren trang chi tiet
        html = self.get("/center/tasks/%s" % task["task_id"],
                        cookie).body.decode()
        self.assertIn("Sửa việc", html)
        self.assertIn("Xóa việc", html)

    def test_update_form_wrong_csrf_rejected(self):
        task = self._make_task()
        cookie, csrf = self.login()
        resp = self.app.handle(self.request(
            "POST", "/center/tasks/%s/update" % task["task_id"],
            form={"title": "X", "body": "Y",
                  "due_at": _future(3)[:16],
                  "csrf_token": "sai"},
            headers={"Cookie": cookie}))
        self.assertEqual(resp.status, 403)
        self.assertEqual(self.store.get_task(
            task["task_id"])["title"], "Viec thu")

    def test_soft_delete_restore_hard_delete_ui_flow(self):
        task = self._make_task()
        cookie, csrf = self.login()
        tid = task["task_id"]
        resp = self.post("/center/tasks/%s/delete" % tid, cookie, csrf,
                         {"reason": "sai noi dung"})
        self.assertEqual(resp.status, 302, resp.body[:300])
        self.assertEqual(self.store.get_task(tid)["status"], "da-xoa")
        # trang chi tiet viec da-xoa: khoi phuc + link xoa han
        html = self.get("/center/tasks/%s" % tid, cookie).body.decode()
        self.assertIn("Khôi phục việc", html)
        self.assertIn("/hard-delete", html)
        # xoa mem khong co ly do -> trang loi, van da-xoa? (chua xoa)
        # (kiem o viec moi)
        task2 = self._make_task()
        resp = self.post("/center/tasks/%s/delete" % task2["task_id"],
                         cookie, csrf, {"reason": ""})
        self.assertEqual(resp.status, 400)
        self.assertEqual(self.store.get_task(
            task2["task_id"])["status"], "moi")
        # khoi phuc
        resp = self.post("/center/tasks/%s/restore" % tid, cookie, csrf,
                         {})
        self.assertEqual(resp.status, 302)
        self.assertEqual(self.store.get_task(tid)["status"], "moi")
        # xoa mem lai -> trang xac nhan xoa han
        self.post("/center/tasks/%s/delete" % tid, cookie, csrf,
                  {"reason": "xoa lai"})
        resp = self.get("/center/tasks/%s/hard-delete" % tid, cookie)
        self.assertEqual(resp.status, 200, resp.body[:200])
        html = resp.body.decode()
        self.assertIn(tid, html)
        self.assertIn('name="confirm"', html)
        # go sai ma viec -> khong xoa
        resp = self.post("/center/tasks/%s/hard-delete" % tid, cookie,
                         csrf, {"confirm": "yes",
                                "task_id_confirm": "t-sai00000000"})
        self.assertEqual(resp.status, 400)
        self.assertIsNotNone(self.store.get_task(tid))
        # thieu checkbox -> khong xoa
        resp = self.post("/center/tasks/%s/hard-delete" % tid, cookie,
                         csrf, {"task_id_confirm": tid})
        self.assertEqual(resp.status, 400)
        self.assertIsNotNone(self.store.get_task(tid))
        # xac nhan dung -> xoa han
        resp = self.post("/center/tasks/%s/hard-delete" % tid, cookie,
                         csrf, {"confirm": "yes",
                                "task_id_confirm": tid})
        self.assertEqual(resp.status, 302, resp.body[:300])
        self.assertIsNone(self.store.get_task(tid))

    def test_hard_delete_page_rejects_live_task(self):
        task = self._make_task()
        cookie, csrf = self.login()
        resp = self.get("/center/tasks/%s/hard-delete"
                        % task["task_id"], cookie)
        self.assertEqual(resp.status, 400)

    def test_set_due_blocked_at_da_bao_xong_ui(self):
        task = self._make_task()
        tid = task["task_id"]
        self.store.change_status(tid, "da-nhan", "muse-phu",
                                 "assigned_to", None, "ui-1")
        self.store.change_status(tid, "dang-lam", "muse-phu",
                                 "assigned_to", None, "ui-2")
        self.store.change_status(tid, "da-bao-xong", "muse-phu",
                                 "assigned_to", None, "ui-3")
        cookie, csrf = self.login()
        resp = self.post("/center/tasks/%s/due" % tid, cookie, csrf,
                         {"due_at": _future(5)[:16]})
        self.assertEqual(resp.status, 400)
        self.assertIn("trả về Đang làm",
                      resp.body.decode(errors="replace"))
