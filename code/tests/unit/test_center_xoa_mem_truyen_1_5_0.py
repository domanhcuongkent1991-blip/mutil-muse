#!/usr/bin/env python3
"""Test xoa mem truyen Toa soan 1.5.0 (thiet ke xoa-mem-truyen-08-12):
delete_story / restore_story / purge_deleted_story, registry
toa_soan_deleted_stories.json (fail-closed), chan FINAL thu hep
(B1), khoi phuc khong kiem FINAL (B2), viec me mat/da-xoa (B3),
phan giai viec me (B4), chan tao trung slug (B5), dedupe truyen
(R4), registry hong (R5), delete_blocked (R2), feed event truyen,
dinh tuyen + handler UI.

unittest, stdlib-only. Khong secret that.
"""

import hashlib
import ipaddress
import shutil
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
from pc.ui import ui_app, ui_auth  # noqa: E402

DUE_FUT = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
SLUG = "nguoi-giu-den"
TITLE = "Người giữ đèn ở bến sông"
CHAPTER_TEXT = "Người giữ đèn ở bến sông\n\nChương một.\n\nĐèn sáng."
PASSWORD = "mat-khau-thu-150"  # mat khau GIA chi dung trong test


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

    def _err(self, fn):
        with self.assertRaises(store_mod.CenterError) as ctx:
            fn()
        return ctx.exception


class _StoryHelper:
    """Dung chung cach dung truyen Toa soan (theo
    test_center_sua_xoa_viec_1_4_0.py)."""

    def _key(self):
        self.counter += 1
        return "ck-%d" % self.counter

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

    def _gate_waiting(self, code, slug=SLUG):
        gate = self._task2("owner", "TOASOAN %s CONG-%s" % (slug, code),
                           "Duyệt", ["muse-chinh"])
        self._status2(gate, "da-nhan", "muse-chinh", "assigned_to")
        self._status2(gate, "dang-lam", "muse-chinh", "assigned_to")
        self._status2(gate, "da-bao-xong", "muse-chinh", "assigned_to")
        return gate

    def _ledger_text(self, final):
        sha = hashlib.sha256(
            CHAPTER_TEXT.encode("utf-8")).hexdigest()
        return ("CHUONG 001 | %s | %s | %s | 2026-12-06T22:00:00+07:00"
                " | muse-chinh"
                % (final["file_id"], final["file_name"], sha))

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
            self._attach2(
                "muse-chinh", parent["task_id"],
                "%s-MA-BAM-FINAL.md" % slug,
                self._ledger_text(final))
        return parent, chapter, final

    def _delete_story(self, slug=SLUG, reason="truyen thu, xoa",
                      key="ck-del-1"):
        return self.store.delete_story(slug, "owner", "owner",
                                       reason, client_key=key)


class TestDeleteStoryBasic(StoreFixture, _StoryHelper):
    def test_delete_hides_story_keeps_tasks_files(self):
        parent, chapter, _final = self._story(ledger=False)
        before_tasks = {tid: t["status"]
                        for tid, t in self.store.list_tasks().items()}
        before_files = len(self.store.list_files())
        entry, dup = self._delete_story()
        self.assertFalse(dup)
        self.assertEqual(entry["parent_task_id"], parent["task_id"])
        self.assertEqual(entry["reason"], "truyen thu, xoa")
        self.assertEqual(entry["deleted_by"], "owner")
        data = reader.list_stories(self.store.toa_soan_snapshot())
        self.assertEqual(data["stories"], [])
        self.assertEqual(len(data["deleted_stories"]), 1)
        self.assertEqual(data["deleted_stories"][0]["slug"], SLUG)
        self.assertFalse(data["deleted_stories"][0]["parent_missing"])
        self.assertIsNone(reader.build_story_view(
            self.store.toa_soan_snapshot(), SLUG))
        self.assertIsNone(reader.chapter_content(
            self.store.toa_soan_snapshot(), SLUG, 1))
        # viec/file/so con nguyen
        self.assertEqual(
            {tid: t["status"]
             for tid, t in self.store.list_tasks().items()},
            before_tasks)
        self.assertEqual(len(self.store.list_files()), before_files)
        # registry co slug + event story_deleted co seq
        self.assertIn(SLUG, self.store.toa_soan_deleted_stories())
        kinds = [row for row in self.store.read_events()
                 if row.get("kind") == "story_deleted"]
        self.assertEqual(len(kinds), 1)
        self.assertEqual(kinds[0]["record"]["slug"], SLUG)
        self.assertEqual(kinds[0]["record"]["parent_task_id"],
                         parent["task_id"])
        self.assertIsNone(kinds[0].get("task_id"))

    def test_restore_returns_story_same_state(self):
        parent, chapter, _final = self._story(ledger=False)
        before = reader.build_story_view(
            self.store.toa_soan_snapshot(), SLUG)
        self._delete_story()
        entry, dup = self.store.restore_story(
            SLUG, "owner", "owner", None, client_key="ck-res-1")
        self.assertFalse(dup)
        self.assertEqual(entry["parent_task_id"], parent["task_id"])
        self.assertEqual(self.store.toa_soan_deleted_stories(), {})
        after = reader.build_story_view(
            self.store.toa_soan_snapshot(), SLUG)
        self.assertIsNotNone(after)
        self.assertEqual(after["title"], before["title"])
        self.assertEqual(after["gate_passed"], before["gate_passed"])
        self.assertEqual(len(after["chapters"]),
                         len(before["chapters"]))
        kinds = [row for row in self.store.read_events()
                 if row.get("kind") == "story_restored"]
        self.assertEqual(len(kinds), 1)
        self.assertEqual(kinds[0]["record"]["slug"], SLUG)

    def test_delete_permission_and_reason(self):
        self._story(ledger=False)
        exc = self._err(lambda: self.store.delete_story(
            SLUG, "muse-phu", "assigned_to", "ly do",
            client_key="ck-p1"))
        self.assertEqual((exc.http_status, exc.error, exc.code),
                         (403, "forbidden", "not_allowed_to_delete_story"))
        exc = self._err(lambda: self.store.delete_story(
            SLUG, "owner", "owner", "   ", client_key="ck-p2"))
        self.assertEqual(exc.error, "note_required")
        exc = self._err(lambda: self.store.delete_story(
            SLUG, "owner", "owner",
            "bot_token: 123456:ABCDEF1234567890abcdef",
            client_key="ck-p3"))
        self.assertEqual(exc.error, "blocked_secret_pattern")
        exc = self._err(lambda: self.store.delete_story(
            SLUG, "owner", "owner", "ly do", client_key=""))
        self.assertEqual(exc.error, "missing_client_key")

    def test_delete_unknown_slug_404(self):
        exc = self._err(lambda: self.store.delete_story(
            "khong-co-truyen", "owner", "owner", "ly do",
            client_key="ck-404"))
        self.assertEqual((exc.http_status, exc.error),
                         (404, "story_not_found"))

    def test_delete_already_deleted_409(self):
        self._story(ledger=False)
        self._delete_story()
        exc = self._err(lambda: self.store.delete_story(
            SLUG, "owner", "owner", "ly do khac",
            client_key="ck-del-2"))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "already_deleted"))


class TestFinalLockStory(StoreFixture, _StoryHelper):
    def test_blocked_by_gate_c(self):
        self._story(ledger=False, gates=("A", "B", "C"))
        view = reader.build_story_view(
            self.store.toa_soan_snapshot(), SLUG)
        self.assertTrue(view["gate_passed"]["C"])
        exc = self._err(lambda: self.store.delete_story(
            SLUG, "owner", "owner", "ly do", client_key="ck-g1"))
        self.assertEqual((exc.http_status, exc.error),
                         (403, "final_locked"))
        # (08/12, F7) Ly do rieng theo tung truong hop, khong
        # con mot ma chung "final_locked".
        self.assertEqual(exc.detail.get("lock_reason"), "gate_c")

    def test_blocked_by_final_in_ledger(self):
        self._story(ledger=True)
        exc = self._err(lambda: self.store.delete_story(
            SLUG, "owner", "owner", "ly do", client_key="ck-g2"))
        self.assertEqual((exc.http_status, exc.error),
                         (403, "final_locked"))
        self.assertEqual(exc.detail.get("lock_reason"),
                         "final_in_ledger")

    def test_final_attached_but_not_in_ledger_allowed(self):
        # (B1) Chi co file *_FINAL.md dinh kem, chua vao so hop le
        # + cong C chua qua -> CHO xoa (200).
        parent, _chapter, _final = self._story(ledger=False)
        entry, dup = self._delete_story()
        self.assertFalse(dup)
        self.assertEqual(entry["parent_task_id"], parent["task_id"])

    def test_empty_or_broken_ledger_allowed(self):
        parent, chapter, _final = self._story(ledger=False)
        self._attach2("muse-chinh", parent["task_id"],
                      "%s-MA-BAM-FINAL.md" % SLUG, "dong hong\n")
        entry, dup = self._delete_story()
        self.assertFalse(dup)

    def test_final_lock_is_per_story(self):
        self._story(slug="truyen-a", ledger=True)
        self._story(slug="truyen-b", ledger=False)
        self.assertTrue(reader.locked_file_ids(
            self.store.toa_soan_snapshot()))
        entry, dup = self.store.delete_story(
            "truyen-b", "owner", "owner", "ly do", client_key="ck-n1")
        self.assertFalse(dup)
        exc = self._err(lambda: self.store.delete_story(
            "truyen-a", "owner", "owner", "ly do", client_key="ck-n2"))
        self.assertEqual(exc.error, "final_locked")

    def test_delete_blocked_display(self):
        # qua cong C -> gate_c
        self._story(ledger=False, gates=("A", "B", "C"))
        view = reader.build_story_view(
            self.store.toa_soan_snapshot(), SLUG)
        self.assertTrue(view["delete_blocked"])
        self.assertEqual(view["delete_block_reason"], "gate_c")
        # FINAL trong so hop le -> final_in_ledger
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _accounts(root)
            store = store_mod.CenterStore(root)
            helper = _StoryHelper()
            helper.store = store
            helper.counter = 0
            helper._story(ledger=True)
            view = reader.build_story_view(store.toa_soan_snapshot(),
                                           SLUG)
            self.assertTrue(view["delete_blocked"])
            self.assertEqual(view["delete_block_reason"],
                             "final_in_ledger")
        # chi co file FINAL chua vao so -> False
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _accounts(root)
            store = store_mod.CenterStore(root)
            helper = _StoryHelper()
            helper.store = store
            helper.counter = 0
            helper._story(ledger=False)
            view = reader.build_story_view(store.toa_soan_snapshot(),
                                           SLUG)
            self.assertFalse(view["delete_blocked"])
            self.assertIsNone(view["delete_block_reason"])


class TestRestoreConditions(StoreFixture, _StoryHelper):
    def test_restore_not_deleted_409(self):
        self._story(ledger=False)
        exc = self._err(lambda: self.store.restore_story(
            SLUG, "owner", "owner", None, client_key="ck-r0"))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "not_deleted"))

    def test_restore_after_delete_gates_not_approved(self):
        # (B2, sua 08/12 theo §14 — dong bang cay viec) Truoc day:
        # xoa xong moi duyet cong C + lap so FINAL trong luc truyen
        # dang bi xoa -> khoi phuc van 200, khong ket. Nay tao /
        # duyet cong luc dang xoa bi chan 409 story_deleted nen
        # khoi phuc khong the ket o gate_c; file FINAL dinh kem
        # luc dang xoa van duoc (file khong dong bang) nhung
        # khong lam cong C qua.
        parent, chapter, final = self._story(ledger=False)
        self._delete_story()
        for code in ("A", "B", "C"):
            exc = self._err(lambda: self._gate(code))
            self.assertEqual((exc.http_status, exc.error),
                             (409, "story_deleted"))
        self._attach2("muse-chinh", parent["task_id"],
                      "%s-MA-BAM-FINAL.md" % SLUG,
                      self._ledger_text(final))
        entry, dup = self.store.restore_story(
            SLUG, "owner", "owner", None, client_key="ck-r1")
        self.assertFalse(dup)
        view = reader.build_story_view(
            self.store.toa_soan_snapshot(), SLUG)
        self.assertFalse(view["gate_passed"]["C"])

    def test_restore_parent_hard_deleted_404_keeps_registry(self):
        parent, chapter, _final = self._story(ledger=False)
        self._delete_story()
        # xoa han ca cay tu la len goc (qua duong 1.4.0)
        self.store.delete_task(chapter["task_id"], "muse-chinh",
                               "assigned_from", "ly do", client_key="k1")
        self.store.delete_task(parent["task_id"], "owner", "owner",
                               "ly do", client_key="k2")
        self.store.hard_delete_task(chapter["task_id"], "owner",
                                    "owner")
        self.store.hard_delete_task(parent["task_id"], "owner",
                                    "owner")
        exc = self._err(lambda: self.store.restore_story(
            SLUG, "owner", "owner", None, client_key="ck-r2"))
        self.assertEqual((exc.http_status, exc.error),
                         (404, "parent_task_not_found"))
        self.assertIn(SLUG, self.store.toa_soan_deleted_stories())
        data = reader.list_stories(self.store.toa_soan_snapshot())
        self.assertEqual(len(data["deleted_stories"]), 1)
        self.assertTrue(data["deleted_stories"][0]["parent_missing"])

    def test_restore_parent_soft_deleted_409_keeps_registry(self):
        parent, chapter, _final = self._story(ledger=False)
        self._delete_story()
        self.store.delete_task(chapter["task_id"], "muse-chinh",
                               "assigned_from", "ly do", client_key="k1")
        self.store.delete_task(parent["task_id"], "owner", "owner",
                               "ly do", client_key="k2")
        exc = self._err(lambda: self.store.restore_story(
            SLUG, "owner", "owner", None, client_key="ck-r3"))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "parent_deleted"))
        self.assertIn(SLUG, self.store.toa_soan_deleted_stories())
        # khoi phuc viec me truoc roi khoi phuc truyen thi duoc
        self.store.restore_task(parent["task_id"], "owner", "owner",
                                None, client_key="k3")
        entry, dup = self.store.restore_story(
            SLUG, "owner", "owner", None, client_key="ck-r4")
        self.assertFalse(dup)

    def test_delete_when_parent_soft_deleted_ok(self):
        parent, chapter, _final = self._story(ledger=False)
        self.store.delete_task(chapter["task_id"], "muse-chinh",
                               "assigned_from", "ly do", client_key="k1")
        self.store.delete_task(parent["task_id"], "owner", "owner",
                               "ly do", client_key="k2")
        entry, dup = self._delete_story()
        self.assertFalse(dup)

    def test_purge_orphan_and_slug_reusable(self):
        parent, chapter, _final = self._story(ledger=False)
        self._delete_story()
        self.store.delete_task(chapter["task_id"], "muse-chinh",
                               "assigned_from", "ly do", client_key="k1")
        self.store.delete_task(parent["task_id"], "owner", "owner",
                               "ly do", client_key="k2")
        self.store.hard_delete_task(chapter["task_id"], "owner",
                                    "owner")
        self.store.hard_delete_task(parent["task_id"], "owner",
                                    "owner")
        entry, dup = self.store.purge_deleted_story(
            SLUG, "owner", "owner", client_key="ck-pg1")
        self.assertFalse(dup)
        self.assertEqual(self.store.toa_soan_deleted_stories(), {})
        kinds = [row for row in self.store.read_events()
                 if row.get("kind") == "story_purged"]
        self.assertEqual(len(kinds), 1)
        self.assertEqual(kinds[0]["record"]["reason"], "parent_gone")
        # slug dung lai duoc: tao viec me moi cung slug -> 200
        task, dup = self.store.create_task(
            "owner", "TOASOAN %s | %s" % (SLUG, TITLE), "TONG-CHUONG: 2",
            "viet", ["muse-chinh"], _future(2), "ck-new-parent",
            leader_account="muse-chinh")
        self.assertFalse(dup)

    def test_purge_parent_exists_409(self):
        self._story(ledger=False)
        self._delete_story()
        exc = self._err(lambda: self.store.purge_deleted_story(
            SLUG, "owner", "owner", client_key="ck-pg2"))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "parent_exists"))
        self.assertIn(SLUG, self.store.toa_soan_deleted_stories())

    def test_purge_not_deleted_409(self):
        self._story(ledger=False)
        exc = self._err(lambda: self.store.purge_deleted_story(
            SLUG, "owner", "owner", client_key="ck-pg3"))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "not_deleted"))


class TestResolveParent(StoreFixture, _StoryHelper):
    def test_duplicate_live_parents_409_no_registry_write(self):
        parent_a = self._task2(
            "owner", "TOASOAN %s | %s" % (SLUG, TITLE),
            "TONG-CHUONG: 2", ["muse-chinh"], leader="muse-chinh")
        # (08/12, N1) Viec me thu 2 gieo truc tiep vao snapshot:
        # create_task nay da chan tao trung slug live (409).
        parent_b = self._inject_parent(SLUG)
        exc = self._err(lambda: self.store.delete_story(
            SLUG, "owner", "owner", "ly do", client_key="ck-dup1"))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "duplicate_slug"))
        self.assertEqual(self.store.toa_soan_deleted_stories(), {})

    def test_unrecognized_parent_403(self):
        # viec me do tai khoan khac giao (khong phai owner)
        parent = self._task2(
            "muse-chinh", "TOASOAN %s | Truyen X" % SLUG,
            "TONG-CHUONG: 2", ["muse-phu"], leader="muse-phu")
        exc = self._err(lambda: self.store.delete_story(
            SLUG, "owner", "owner", "ly do", client_key="ck-un1"))
        self.assertEqual((exc.http_status, exc.error),
                         (403, "final_locked_unrecognized"))

    def test_parent_with_parent_task_id_403(self):
        outer = self._task2(
            "owner", "TOASOAN %s | %s" % (SLUG, TITLE),
            "TONG-CHUONG: 2", ["muse-chinh"], leader="muse-chinh")
        child = self._task2(
            "muse-chinh", "TOASOAN truyen-lac | Truyen lac",
            "Viec con", ["muse-phu"], parent=outer["task_id"])
        exc = self._err(lambda: self.store.delete_story(
            "truyen-lac", "owner", "owner", "ly do",
            client_key="ck-un2"))
        self.assertEqual((exc.http_status, exc.error),
                         (403, "final_locked_unrecognized"))

    def test_one_live_plus_one_deleted_parent(self):
        parent_b = self._task2(
            "owner", "TOASOAN %s | %s" % (SLUG, TITLE),
            "TONG-CHUONG: 2", ["muse-chinh"], leader="muse-chinh")
        self.store.delete_task(parent_b["task_id"], "owner", "owner",
                               "ly do", client_key="ck-dup2")
        parent_a = self._task2(
            "owner", "TOASOAN %s | %s" % (SLUG, TITLE),
            "TONG-CHUONG: 2", ["muse-chinh"], leader="muse-chinh")
        entry, dup = self._delete_story()
        self.assertFalse(dup)
        self.assertEqual(entry["parent_task_id"], parent_a["task_id"])


class TestSlugDeleted(StoreFixture, _StoryHelper):
    def test_create_parent_same_slug_blocked(self):
        self._story(ledger=False)
        self._delete_story()
        exc = self._err(lambda: self.store.create_task(
            "owner", "TOASOAN %s | %s" % (SLUG, TITLE),
            "TONG-CHUONG: 2", "viet", ["muse-chinh"], _future(2),
            "ck-slug1", leader_account="muse-chinh"))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "slug_deleted"))

    def test_create_non_story_task_unaffected(self):
        self._story(ledger=False)
        self._delete_story()
        task, dup = self.store.create_task(
            "muse-chinh", "Viec thuong", "Noi dung", "nghien-cuu",
            ["muse-phu"], _future(2), "ck-slug2")
        self.assertFalse(dup)


class TestDedupeStory(StoreFixture, _StoryHelper):
    def test_replay_same_key_duplicate(self):
        self._story(ledger=False)
        self._delete_story(key="ck-dd1")
        before = len(self.store.read_events())
        entry, dup = self.store.delete_story(
            SLUG, "owner", "owner", "truyen thu, xoa",
            client_key="ck-dd1")
        self.assertTrue(dup)
        self.assertEqual(len(self.store.read_events()), before)
        exc = self._err(lambda: self.store.delete_story(
            SLUG, "owner", "owner", "ly do khac",
            client_key="ck-dd1"))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "client_key_conflict"))

    def test_delete_restore_delete_same_key_is_new(self):
        self._story(ledger=False)
        self._delete_story(key="ck-dd2")
        self.store.restore_story(SLUG, "owner", "owner", None,
                                 client_key="ck-dd3")
        entry, dup = self.store.delete_story(
            SLUG, "owner", "owner", "truyen thu, xoa",
            client_key="ck-dd2")
        self.assertFalse(dup)
        kinds = [row for row in self.store.read_events()
                 if row.get("kind") == "story_deleted"]
        self.assertEqual(len(kinds), 2)

    def test_restore_replay_same_key_duplicate(self):
        self._story(ledger=False)
        self._delete_story(key="ck-dd4")
        self.store.restore_story(SLUG, "owner", "owner", "khoi phuc",
                                 client_key="ck-dd5")
        before = len(self.store.read_events())
        _entry, dup = self.store.restore_story(
            SLUG, "owner", "owner", "khoi phuc", client_key="ck-dd5")
        self.assertTrue(dup)
        self.assertEqual(len(self.store.read_events()), before)


class TestRegistryBroken(StoreFixture, _StoryHelper):
    def _break_registry(self):
        (self.store.deleted_stories_path).write_text(
            "{json hong", encoding="utf-8")

    def test_broken_registry_fail_closed(self):
        self._story(ledger=False)
        self._delete_story()
        self._break_registry()
        exc = self._err(lambda: self.store.toa_soan_deleted_stories())
        self.assertEqual((exc.http_status, exc.error),
                         (500, "deleted_registry_broken"))
        exc = self._err(lambda: self.store.toa_soan_snapshot())
        self.assertEqual((exc.http_status, exc.error),
                         (500, "deleted_registry_broken"))
        exc = self._err(lambda: self.store.delete_story(
            SLUG, "owner", "owner", "ly do", client_key="ck-rb1"))
        self.assertEqual(exc.error, "deleted_registry_broken")
        exc = self._err(lambda: self.store.restore_story(
            SLUG, "owner", "owner", None, client_key="ck-rb2"))
        self.assertEqual(exc.error, "deleted_registry_broken")
        exc = self._err(lambda: self.store.create_task(
            "owner", "TOASOAN %s | %s" % (SLUG, TITLE),
            "TONG-CHUONG: 2", "viet", ["muse-chinh"], _future(2),
            "ck-rb3", leader_account="muse-chinh"))
        self.assertEqual(exc.error, "deleted_registry_broken")
        # truyen da xoa KHONG hien lai lang le; khoi phuc tu ban
        # sao luu (ghi lai registry hop le) thi doc lai binh thuong
        self.store._write_deleted_stories_locked({
            SLUG: {"deleted_by": "owner",
                   "deleted_at": "2026-12-08T08:00:00+07:00",
                   "reason": "truyen thu, xoa",
                   "parent_task_id": "t-000000000000"}})
        data = self.store.toa_soan_deleted_stories()
        self.assertIn(SLUG, data)

    def test_missing_registry_is_empty(self):
        self.assertFalse(self.store.deleted_stories_path.exists())
        self.assertEqual(self.store.toa_soan_deleted_stories(), {})
        self._story(ledger=False)
        entry, dup = self._delete_story()
        self.assertFalse(dup)
        self.assertTrue(self.store.deleted_stories_path.exists())


class TestWaitingGatesAndFeed(StoreFixture, _StoryHelper):
    def test_waiting_gates_exclude_deleted(self):
        self._story(ledger=False)
        self._gate_waiting("A")
        self.assertEqual(self.store.toa_soan_waiting_gates(), 1)
        snapshot = self.store.toa_soan_snapshot()
        self.assertEqual(reader.count_waiting_gates(snapshot), 1)
        self._delete_story()
        self.assertEqual(self.store.toa_soan_waiting_gates(), 0)
        snapshot = self.store.toa_soan_snapshot()
        self.assertEqual(reader.count_waiting_gates(snapshot), 0)

    def test_feed_returns_story_events(self):
        parent, chapter, _final = self._story(ledger=False)
        self._delete_story()
        self.store.restore_story(SLUG, "owner", "owner", None,
                                 client_key="ck-fd1")
        feed, _latest, _floor = self.store.get_feed(0)
        story_rows = [row for row in feed
                      if row["kind"].startswith("story_")]
        self.assertEqual([row["kind"] for row in story_rows],
                         ["story_deleted", "story_restored"])
        for row in story_rows:
            self.assertIsNone(row["task_id"])
            self.assertEqual(row["record"]["slug"], SLUG)
        # khong doi trang thai viec nao phia hub
        self.assertEqual(self.store.get_task(
            parent["task_id"])["status"], "moi")
        self.assertEqual(self.store.get_task(
            chapter["task_id"])["status"], "moi")


# --- Receiver: tao viec me trung slug da xoa -> 409 slug_deleted ----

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
        }}))
    for name in ("muse-chinh", "muse-phu"):
        (root / "secrets" / ("center-%s.fetch_secret" % name)).write_text(
            "TEST-FAKE-FETCH-%s\n" % name.upper())
        (root / "secrets" / ("center-%s.push_secret" % name)).write_text(
            "TEST-FAKE-PUSH-%s\n" % name.upper())
    return root


def _serve_rc(make_server_fn):
    server = make_server_fn()
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever,
                              kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    return server, port, thread


def _http_rc(port, method, path, payload=None, secret="TEST-FAKE-PUSH-MUSE-CHINH"):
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


class TestReceiverSlugDeleted(StoreFixture, _StoryHelper):
    def setUp(self):
        super().setUp()
        self.rc_root = _build_rc_root(self.tmp.name + "-rc")
        self.networks = [ipaddress.ip_network("127.0.0.0/8"),
                         ipaddress.ip_network("::1/128")]
        self.ctx = receiver.ReceiverContext(
            self.rc_root, self.networks, log_fn=lambda msg: None,
            min_gap=0)
        self.server, self.port, self.thread = _serve_rc(
            lambda: receiver.make_server(self.ctx, "127.0.0.1", 0))
        self.addCleanup(self._stop_rc)
        self.addCleanup(shutil.rmtree, self.rc_root, True)

    def _stop_rc(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def test_receiver_create_parent_slug_deleted_409(self):
        # dung chung kho trung tam: store cua receiver cung root
        # voi store test (rc_root rieng) — dung store tren rc_root
        rc_store = store_mod.CenterStore(self.rc_root)
        rc_store.create_task(
            "owner", "TOASOAN %s | %s" % (SLUG, TITLE),
            "TONG-CHUONG: 2", "viet", ["muse-chinh"], _future(2),
            "ck-rc-story", leader_account="muse-chinh")
        rc_store.delete_story(SLUG, "owner", "owner", "truyen thu",
                              client_key="ck-rc-del")
        status, body = _http_rc(
            self.port, "POST", "/v1/center/muse-chinh/tasks",
            {"title": "TOASOAN %s | %s" % (SLUG, TITLE),
             "body": "TONG-CHUONG: 2", "kind": "viet",
             "assigned_to": ["muse-phu"],
             "due_at": _future(2), "client_key": "ck-rc-slug"})
        self.assertEqual(status, 409, body)
        self.assertEqual(body["error"], "slug_deleted")


# --- UI handler -------------------------------------------------------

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
                "muse-1996": {"display_name": "Muse 1996",
                             "center_participating": True},
                "muse-1992-a": {"display_name": "Muse 1992a",
                             "center_participating": True},
                "muse-buikhatnhu": {"display_name": "Muse BKHN",
                             "center_participating": True},
                "muse-phu": {"display_name": "Muse phụ",
                             "center_participating": True}}}),
            encoding="utf-8")
        hashed = ui_auth.hash_password(PASSWORD, n=2 ** 10, r=8, p=1)
        (self.root / "ui-config" / "password.hash").write_text(
            hashed + "\n", encoding="utf-8")
        for name in ("muse-chinh", "muse-1996", "muse-1992-a",
                     "muse-buikhatnhu", "muse-phu"):
            (self.root / "secrets" / ("center-%s.fetch_secret" % name)
             ).write_text("TEST-FAKE-FETCH-%s\n" % name.upper())
            (self.root / "secrets" / ("center-%s.push_secret" % name)
             ).write_text("TEST-FAKE-PUSH-%s\n" % name.upper())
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


class TestUiStoryDelete(UiFixture, _StoryHelper):
    def test_confirm_page_delete_restore_flow(self):
        self._story(ledger=False)
        cookie, csrf = self.login()
        # trang chi tiet co nut Xoa truyen
        resp = self.get("/toa-soan/%s" % SLUG, cookie)
        self.assertEqual(resp.status, 200)
        self.assertIn("/toa-soan/%s/xoa" % SLUG, resp.body.decode("utf-8"))
        # trang xac nhan: du so chuong/viec/file/cong
        resp = self.get("/toa-soan/%s/xoa" % SLUG, cookie)
        self.assertEqual(resp.status, 200)
        self.assertIn("Lý do xóa", resp.body.decode("utf-8"))
        self.assertIn("Số chương:", resp.body.decode("utf-8"))
        # POST thieu ly do -> khong xoa
        resp = self.post("/toa-soan/%s/xoa" % SLUG, cookie, csrf,
                         {"reason": "", "confirm": "yes"})
        self.assertEqual(resp.status, 400)
        self.assertIn(SLUG, [s["slug"] for s in reader.list_stories(
            self.store.toa_soan_snapshot())["stories"]])
        # POST thieu checkbox -> khong xoa
        resp = self.post("/toa-soan/%s/xoa" % SLUG, cookie, csrf,
                         {"reason": "truyen thu"})
        self.assertEqual(resp.status, 400)
        # POST du -> ve danh sach, truyen bien mat, muc Da xoa (1)
        resp = self.post("/toa-soan/%s/xoa" % SLUG, cookie, csrf,
                         {"reason": "truyen thu", "confirm": "yes"})
        self.assertEqual(resp.status, 302)
        self.assertEqual(resp.headers["Location"], "/toa-soan")
        resp = self.get("/toa-soan", cookie)
        self.assertEqual(resp.status, 200)
        self.assertIn("Đã xóa (1)", resp.body.decode("utf-8"))
        self.assertNotIn('<h2><a href="/toa-soan/%s">' % SLUG,
                         resp.body.decode("utf-8"))
        # mo link truc tiep truyen da xoa -> trang da xoa mem
        resp = self.get("/toa-soan/%s" % SLUG, cookie)
        self.assertEqual(resp.status, 200)
        self.assertIn("đã xóa mềm", resp.body.decode("utf-8"))
        self.assertIn("Khôi phục truyện", resp.body.decode("utf-8"))
        # mo chuong cua truyen da xoa -> chuyen ve trang da xoa
        resp = self.get("/toa-soan/%s/chuong/001" % SLUG, cookie)
        self.assertEqual(resp.status, 302)
        self.assertEqual(resp.headers["Location"],
                         "/toa-soan/%s" % SLUG)
        # GET khoi-phuc -> 405
        resp = self.get("/toa-soan/%s/khoi-phuc" % SLUG, cookie)
        self.assertEqual(resp.status, 405)
        # khoi phuc -> truyen ve lai danh sach
        resp = self.post("/toa-soan/%s/khoi-phuc" % SLUG, cookie, csrf)
        self.assertEqual(resp.status, 302)
        self.assertEqual(resp.headers["Location"],
                         "/toa-soan/%s" % SLUG)
        resp = self.get("/toa-soan", cookie)
        self.assertIn('<h2><a href="/toa-soan/%s">' % SLUG, resp.body.decode("utf-8"))
        self.assertNotIn("Đã xóa (1)", resp.body.decode("utf-8"))

    def test_delete_blocked_ui_gate_c(self):
        self._story(ledger=False, gates=("A", "B", "C"))
        cookie, csrf = self.login()
        resp = self.get("/toa-soan/%s" % SLUG, cookie)
        self.assertEqual(resp.status, 200)
        self.assertIn("disabled", resp.body.decode("utf-8"))
        self.assertIn("cổng C", resp.body.decode("utf-8"))
        # trang xac nhan bi chan 403
        resp = self.get("/toa-soan/%s/xoa" % SLUG, cookie)
        self.assertEqual(resp.status, 403)
        self.assertIn("cổng C", resp.body.decode("utf-8"))
        # POST truc tiep van 403, truyen con nguyen
        resp = self.post("/toa-soan/%s/xoa" % SLUG, cookie, csrf,
                         {"reason": "co xoa", "confirm": "yes"})
        self.assertEqual(resp.status, 403)
        self.assertIn(SLUG, [s["slug"] for s in reader.list_stories(
            self.store.toa_soan_snapshot())["stories"]])

    def test_delete_blocked_ui_final_in_ledger(self):
        self._story(ledger=True)
        cookie, csrf = self.login()
        resp = self.get("/toa-soan/%s" % SLUG, cookie)
        self.assertIn("disabled", resp.body.decode("utf-8"))
        self.assertIn("sổ mã băm", resp.body.decode("utf-8"))

    def test_form_maps_slug_deleted(self):
        # (B5, §4.3) Kiem registry trong create_task bao truong hop
        # viec me da bi xoa han nhung slug van trong registry (muc
        # mo coi): pre-check quet list_tasks khong thay gi, create
        # moi nem slug_deleted -> form map dung thong bao.
        parent, chapter, _final = self._story(ledger=False)
        self._delete_story()
        self.store.delete_task(chapter["task_id"], "muse-chinh",
                               "assigned_from", "ly do", client_key="k1")
        self.store.delete_task(parent["task_id"], "owner", "owner",
                               "ly do", client_key="k2")
        self.store.hard_delete_task(chapter["task_id"], "owner",
                                    "owner")
        self.store.hard_delete_task(parent["task_id"], "owner",
                                    "owner")
        cookie, csrf = self.login()
        # Ten phai slugify ve dung "nguoi-giu-den" (ten day du
        # "Nguoi giu den o ben song" slugify ra slug khac).
        resp = self.post("/toa-soan/y-tuong-moi", cookie, csrf, {
            "title": "Người giữ đèn", "idea": "Y tuong moi",
            "genre": "Ngon tinh", "chapters": "10",
            "due": "2030-01-01", "leader": "muse-chinh",
            "outline": "muse-1996", "writer": "muse-1992-a",
            "checker": "muse-buikhatnhu",
            "dedupe_token": "tok-form-slug-1"})
        self.assertEqual(resp.status, 400)
        self.assertIn("đang bị xóa mềm", resp.body.decode("utf-8"))
        self.assertNotIn("Không tạo được việc, thử lại sau.",
                         resp.body.decode("utf-8"))

    def test_registry_broken_ui_500(self):
        self._story(ledger=False)
        cookie, csrf = self.login()
        (self.store.deleted_stories_path).write_text(
            "{json hong", encoding="utf-8")
        resp = self.get("/toa-soan", cookie)
        self.assertEqual(resp.status, 500)
        self.assertIn("Không đọc được sổ truyện đã xóa", resp.body.decode("utf-8"))

    def test_orphan_purge_flow(self):
        parent, chapter, _final = self._story(ledger=False)
        cookie, csrf = self.login()
        self.post("/toa-soan/%s/xoa" % SLUG, cookie, csrf,
                  {"reason": "truyen thu", "confirm": "yes"})
        # xoa han viec me (qua store, tu la len goc)
        self.store.delete_task(chapter["task_id"], "muse-chinh",
                               "assigned_from", "ly do", client_key="k1")
        self.store.delete_task(parent["task_id"], "owner", "owner",
                               "ly do", client_key="k2")
        self.store.hard_delete_task(chapter["task_id"], "owner",
                                    "owner")
        self.store.hard_delete_task(parent["task_id"], "owner",
                                    "owner")
        resp = self.get("/toa-soan", cookie)
        self.assertIn("không khôi phục được", resp.body.decode("utf-8"))
        self.assertIn("Gỡ khỏi danh sách", resp.body.decode("utf-8"))
        # khoi phuc muc mo coi -> 409
        resp = self.post("/toa-soan/%s/khoi-phuc" % SLUG, cookie, csrf)
        self.assertEqual(resp.status, 404)
        # go khoi danh sach -> muc bien mat, slug dung lai duoc
        resp = self.post("/toa-soan/%s/go-khoi-danh-sach" % SLUG,
                         cookie, csrf, {"confirm": "yes"})
        self.assertEqual(resp.status, 302)
        resp = self.get("/toa-soan", cookie)
        self.assertNotIn("Đã xóa (1)", resp.body.decode("utf-8"))
        self.assertEqual(self.store.toa_soan_deleted_stories(), {})

    def test_purge_parent_exists_409(self):
        self._story(ledger=False)
        cookie, csrf = self.login()
        self.post("/toa-soan/%s/xoa" % SLUG, cookie, csrf,
                  {"reason": "truyen thu", "confirm": "yes"})
        resp = self.post("/toa-soan/%s/go-khoi-danh-sach" % SLUG,
                         cookie, csrf, {"confirm": "yes"})
        self.assertEqual(resp.status, 409)
        self.assertIn(SLUG, self.store.toa_soan_deleted_stories())

    def test_version_is_1_5_0(self):
        from pc.ui import ui_pages
        self.assertEqual(ui_pages.APP_VERSION, "1.5.0")


class TestPhanBienDot2(StoreFixture, _StoryHelper):
    """(08/12, phan bien dot 2) N1/N2/N3/N4 — cum Xoa truyen /
    Trung slug. Gieo trung slug truc tiep vao snapshot vi
    create_task nay da chan tao trung (xem _inject_parent)."""

    def _hard_delete_tree(self, parent_id, chapter_id):
        self.store.delete_task(chapter_id, "muse-chinh",
                               "assigned_from", "ly do",
                               client_key=self._key())
        self.store.delete_task(parent_id, "owner", "owner", "ly do",
                               client_key=self._key())
        self.store.hard_delete_task(chapter_id, "owner", "owner")
        self.store.hard_delete_task(parent_id, "owner", "owner")

    # -- N1 ------------------------------------------------------
    def test_n1_cleanup_duplicate_parents_via_delete_task(self):
        parent_a = self._task2(
            "owner", "TOASOAN %s | %s" % (SLUG, TITLE),
            "TONG-CHUONG: 2", ["muse-chinh"], leader="muse-chinh")
        parent_b = self._inject_parent(SLUG)
        exc = self._err(lambda: self.store.delete_story(
            SLUG, "owner", "owner", "ly do", client_key="ck-n1a"))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "duplicate_slug"))
        deleted, dup = self.store.delete_task(
            parent_b["task_id"], "owner", "owner", "don trung",
            client_key="ck-n1b")
        self.assertFalse(dup)
        self.assertEqual(deleted["status"], "da-xoa")
        # Viec con lai nhan dien duoc tro lai.
        self.assertIsNotNone(reader.build_story_view(
            self.store.toa_soan_snapshot(), SLUG))
        removed = self.store.hard_delete_task(
            parent_b["task_id"], "owner", "owner")
        self.assertEqual(removed["task_id"], parent_b["task_id"])
        entry, dup = self._delete_story(key="ck-n1c")
        self.assertFalse(dup)
        self.assertEqual(entry["parent_task_id"],
                         parent_a["task_id"])

    def test_n1_duplicate_with_final_still_blocked(self):
        parent_a, _chapter, _final = self._story(
            slug="truyen-x", ledger=True)
        parent_b = self._inject_parent("truyen-x", "Truyen X")
        exc = self._err(lambda: self.store.delete_task(
            parent_b["task_id"], "owner", "owner", "don trung",
            client_key="ck-n1d"))
        self.assertEqual((exc.http_status, exc.error),
                         (403, "final_locked"))
        self.assertEqual(exc.detail.get("lock_reason"),
                         "final_locked_unrecognized")

    def test_n1_create_second_live_parent_blocked(self):
        self._story(ledger=False)
        exc = self._err(lambda: self.store.create_task(
            "owner", "TOASOAN %s | %s" % (SLUG, TITLE),
            "TONG-CHUONG: 2", "viet", ["muse-chinh"], _future(2),
            "ck-n1e", leader_account="muse-chinh"))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "duplicate_slug"))

    def test_n1_create_after_parent_soft_deleted_ok(self):
        parent = self._task2(
            "owner", "TOASOAN %s | %s" % (SLUG, TITLE),
            "TONG-CHUONG: 2", ["muse-chinh"], leader="muse-chinh")
        self.store.delete_task(parent["task_id"], "owner", "owner",
                               "ly do", client_key="ck-n1f")
        task, dup = self.store.create_task(
            "owner", "TOASOAN %s | %s" % (SLUG, TITLE),
            "TONG-CHUONG: 2", "viet", ["muse-chinh"], _future(2),
            "ck-n1g", leader_account="muse-chinh")
        self.assertFalse(dup)
        self.assertEqual(task["status"], "moi")

    # -- N2 ------------------------------------------------------
    def test_n2_rename_plain_task_to_deleted_slug_blocked(self):
        self._story(ledger=False)
        plain, _ = self.store.create_task(
            "owner", "Viec linh tinh", "body", "viet", ["muse-chinh"],
            _future(2), self._key())
        self._delete_story()
        exc = self._err(lambda: self.store.update_task(
            plain["task_id"], "owner", "owner",
            {"title": "TOASOAN %s | Ten moi" % SLUG},
            note="doi ten", client_key=self._key()))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "slug_deleted"))

    def test_n2_rename_plain_task_to_live_slug_blocked(self):
        self._story(ledger=False)
        plain, _ = self.store.create_task(
            "owner", "Viec linh tinh", "body", "viet", ["muse-chinh"],
            _future(2), self._key())
        exc = self._err(lambda: self.store.update_task(
            plain["task_id"], "owner", "owner",
            {"title": "TOASOAN %s | Ten moi" % SLUG},
            note="doi ten", client_key=self._key()))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "duplicate_slug"))

    def test_n2_rename_registered_parent_display_name_ok(self):
        parent, _chapter, _final = self._story(ledger=False)
        self._delete_story()
        task, dup = self.store.update_task(
            parent["task_id"], "owner", "owner",
            {"title": "TOASOAN %s | Ten moi" % SLUG},
            note="doi ten", client_key=self._key())
        self.assertFalse(dup)
        self.assertEqual(task["title"],
                         "TOASOAN %s | Ten moi" % SLUG)

    def test_n2_tag_create_parent_deleted_slug_blocked(self):
        self._story(ledger=False)
        self._delete_story()
        exc = self._err(lambda: self.store.create_task_from_tag(
            "owner", "TOASOAN %s | Truyen Thu\nmo ta" % SLUG,
            "m-0000000000b1", ["muse-chinh"]))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "slug_deleted"))

    def test_n2_tag_create_plain_task_ok(self):
        task, dup = self.store.create_task_from_tag(
            "owner", "Lam viec gi do\nmo ta", "m-0000000000b2",
            ["muse-chinh"])
        self.assertFalse(dup)
        self.assertEqual(task["title"], "Lam viec gi do")

    def test_n2_restore_with_duplicate_parent_409_keeps_registry(self):
        parent, _chapter, _final = self._story(ledger=False)
        self._delete_story()
        self._inject_parent(SLUG)
        exc = self._err(lambda: self.store.restore_story(
            SLUG, "owner", "owner", None, client_key="ck-n2a"))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "duplicate_slug"))
        self.assertIn(SLUG, self.store.toa_soan_deleted_stories())

    def test_n2_restore_resolves_to_other_parent_409(self):
        parent = self._task2(
            "owner", "TOASOAN %s | %s" % (SLUG, TITLE),
            "TONG-CHUONG: 2", ["muse-chinh"], leader="muse-chinh")
        # Viec me da ghi chuyen sang "huy" (terminal, khong phai
        # da-xoa) de phan giai chi con viec me moi -> phan giai
        # ra viec khac viec da ghi. (08/12, §14: doi trang thai
        # bi chan luc dang xoa mem nen huy TRUOC khi xoa — trang
        # thai luc khoi phuc moi la cai phan giai nhin vao.)
        self._status2(parent, "huy", "owner", "owner")
        self._delete_story()
        self._inject_parent(SLUG)
        exc = self._err(lambda: self.store.restore_story(
            SLUG, "owner", "owner", None, client_key="ck-n2e"))
        self.assertEqual((exc.http_status, exc.error),
                         (409, "parent_unrecognized"))
        self.assertIn(SLUG, self.store.toa_soan_deleted_stories())

    # -- N3 ------------------------------------------------------
    def test_n3_delete_after_purge_same_key_is_new(self):
        parent, chapter, _final = self._story(ledger=False)
        self._delete_story(key="ck-n3a")
        self._hard_delete_tree(parent["task_id"], chapter["task_id"])
        self.store.purge_deleted_story(
            SLUG, "owner", "owner", client_key="ck-n3b")
        self.assertEqual(self.store.toa_soan_deleted_stories(), {})
        self._task2("owner", "TOASOAN %s | %s" % (SLUG, TITLE),
                    "TONG-CHUONG: 2", ["muse-chinh"],
                    leader="muse-chinh")
        entry, dup = self.store.delete_story(
            SLUG, "owner", "owner", "truyen thu, xoa",
            client_key="ck-n3a")
        self.assertFalse(dup)
        self.assertIn(SLUG, self.store.toa_soan_deleted_stories())

    def test_n3_delete_after_purge_different_reason_no_conflict(self):
        parent, chapter, _final = self._story(ledger=False)
        self._delete_story(key="ck-n3c")
        self._hard_delete_tree(parent["task_id"], chapter["task_id"])
        self.store.purge_deleted_story(
            SLUG, "owner", "owner", client_key="ck-n3d")
        self._task2("owner", "TOASOAN %s | %s" % (SLUG, TITLE),
                    "TONG-CHUONG: 2", ["muse-chinh"],
                    leader="muse-chinh")
        entry, dup = self.store.delete_story(
            SLUG, "owner", "owner", "ly do khac",
            client_key="ck-n3c")
        self.assertFalse(dup)
        self.assertIn(SLUG, self.store.toa_soan_deleted_stories())

    def test_n3_delete_after_purge_no_parent_404_not_dup(self):
        parent, chapter, _final = self._story(ledger=False)
        self._delete_story(key="ck-n3e")
        self._hard_delete_tree(parent["task_id"], chapter["task_id"])
        self.store.purge_deleted_story(
            SLUG, "owner", "owner", client_key="ck-n3f")
        exc = self._err(lambda: self.store.delete_story(
            SLUG, "owner", "owner", "truyen thu, xoa",
            client_key="ck-n3e"))
        self.assertEqual((exc.http_status, exc.error),
                         (404, "story_not_found"))

    # -- N4 ------------------------------------------------------
    def test_n4_append_failure_leaves_registry_empty_retry_ok(self):
        self._story(ledger=False)
        orig = store_mod.CenterStore._append_event_locked

        def boom(self, events, seq, row):
            if row.get("kind") == "story_deleted":
                raise OSError("gia lap day dia")
            return orig(self, events, seq, row)

        store_mod.CenterStore._append_event_locked = boom
        try:
            with self.assertRaises(OSError):
                self.store.delete_story(
                    SLUG, "owner", "owner", "xoa", client_key="ck-n4a")
        finally:
            store_mod.CenterStore._append_event_locked = orig
        self.assertEqual(self.store.toa_soan_deleted_stories(), {})
        self.assertNotIn(
            "story_deleted",
            [r.get("kind") for r in self.store._read_events_locked()])
        entry, dup = self.store.delete_story(
            SLUG, "owner", "owner", "xoa", client_key="ck-n4a")
        self.assertFalse(dup)
        self.assertIn(SLUG, self.store.toa_soan_deleted_stories())
        self.assertIn(
            "story_deleted",
            [r.get("kind") for r in self.store._read_events_locked()])

    def test_n4_registry_write_failure_repaired_on_retry(self):
        self._story(ledger=False)
        orig_write = self.store._write_deleted_stories_locked
        calls = {"n": 0}

        def boom_once(data):
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError("gia lap ghi registry hong")
            return orig_write(data)

        self.store._write_deleted_stories_locked = boom_once
        try:
            with self.assertRaises(OSError):
                self.store.delete_story(
                    SLUG, "owner", "owner", "xoa", client_key="ck-n4b")
        finally:
            self.store._write_deleted_stories_locked = orig_write
        # Event da append, registry chua ghi -> retry cung key
        # tu sua registry (khong tra entry rong).
        self.assertIn(
            "story_deleted",
            [r.get("kind") for r in self.store._read_events_locked()])
        entry, dup = self.store.delete_story(
            SLUG, "owner", "owner", "xoa", client_key="ck-n4b")
        self.assertTrue(dup)
        self.assertEqual(entry.get("reason"), "xoa")
        self.assertIn(SLUG, self.store.toa_soan_deleted_stories())

    def test_n4_restore_append_failure_keeps_registry(self):
        self._story(ledger=False)
        self._delete_story()
        orig = store_mod.CenterStore._append_event_locked

        def boom(self, events, seq, row):
            if row.get("kind") == "story_restored":
                raise OSError("gia lap day dia")
            return orig(self, events, seq, row)

        store_mod.CenterStore._append_event_locked = boom
        try:
            with self.assertRaises(OSError):
                self.store.restore_story(
                    SLUG, "owner", "owner", None, client_key="ck-n4c")
        finally:
            store_mod.CenterStore._append_event_locked = orig
        self.assertIn(SLUG, self.store.toa_soan_deleted_stories())
        entry, dup = self.store.restore_story(
            SLUG, "owner", "owner", None, client_key="ck-n4c")
        self.assertFalse(dup)
        self.assertEqual(self.store.toa_soan_deleted_stories(), {})
class TestPhanBienDot2P3(UiFixture, _StoryHelper):
    """(08/12, phan bien dot 2 — cum P3: N5, N6/F6, N8)."""

    def test_n5_restore_twice_is_idempotent_redirect(self):
        self._story(ledger=False)
        cookie, csrf = self.login()
        resp = self.post("/toa-soan/%s/xoa" % SLUG, cookie, csrf,
                         {"reason": "truyen thu", "confirm": "yes"})
        self.assertEqual(resp.status, 302)
        resp = self.post("/toa-soan/%s/khoi-phuc" % SLUG, cookie, csrf)
        self.assertEqual(resp.status, 302)
        self.assertEqual(resp.headers["Location"],
                         "/toa-soan/%s" % SLUG)
        # Bam 2 lan (key moi moi POST): lan 2 ve trang chi tiet,
        # khong trang loi; truyen van song trong danh sach.
        resp = self.post("/toa-soan/%s/khoi-phuc" % SLUG, cookie, csrf)
        self.assertEqual(resp.status, 302)
        self.assertEqual(resp.headers["Location"],
                         "/toa-soan/%s" % SLUG)
        self.assertIn(SLUG, [s["slug"] for s in reader.list_stories(
            self.store.toa_soan_snapshot())["stories"]])

    def test_n5_restore_never_deleted_is_idempotent(self):
        self._story(ledger=False)
        cookie, csrf = self.login()
        resp = self.post("/toa-soan/%s/khoi-phuc" % SLUG, cookie, csrf)
        self.assertEqual(resp.status, 302)
        self.assertEqual(resp.headers["Location"],
                         "/toa-soan/%s" % SLUG)

    def test_n5_restore_unknown_slug_stays_409(self):
        # Slug la (khong co truyen): giu trang loi 409 theo §4.4,
        # khong redirect vo trang chi tiet khong ton tai.
        self._story(ledger=False)
        cookie, csrf = self.login()
        resp = self.post("/toa-soan/khong-co-truyen/khoi-phuc",
                         cookie, csrf)
        self.assertEqual(resp.status, 409)
        self.assertIn("Chỉ khôi phục được truyện đã xóa mềm.",
                      resp.body.decode("utf-8"))

    def test_n6_delete_reason_too_long_vietnamese(self):
        self._story(ledger=False)
        cookie, csrf = self.login()
        # Trang xac nhan chan do dai ngay o trinh duyet.
        resp = self.get("/toa-soan/%s/xoa" % SLUG, cookie)
        self.assertIn('maxlength="5000"', resp.body.decode("utf-8"))
        # POST truc tiep ly do 5001 ky tu: 400, cau tieng Viet,
        # khong ma tho; truyen khong bi xoa.
        resp = self.post("/toa-soan/%s/xoa" % SLUG, cookie, csrf,
                         {"reason": "x" * 5001, "confirm": "yes"})
        body = resp.body.decode("utf-8")
        self.assertEqual(resp.status, 400)
        self.assertIn("tối đa 5000 ký tự", body)
        self.assertNotIn("note_too_long", body)
        self.assertIn(SLUG, [s["slug"] for s in reader.list_stories(
            self.store.toa_soan_snapshot())["stories"]])
        # Ly do dung 5000 ky tu: xoa duoc binh thuong.
        resp = self.post("/toa-soan/%s/xoa" % SLUG, cookie, csrf,
                         {"reason": "x" * 5000, "confirm": "yes"})
        self.assertEqual(resp.status, 302)

    def test_n6_restore_note_too_long_vietnamese(self):
        self._story(ledger=False)
        self._delete_story()
        cookie, csrf = self.login()
        resp = self.post("/toa-soan/%s/khoi-phuc" % SLUG, cookie, csrf,
                         {"note": "y" * 5001})
        body = resp.body.decode("utf-8")
        self.assertEqual(resp.status, 400)
        self.assertIn("tối đa 5000 ký tự", body)
        self.assertNotIn("note_too_long", body)
        self.assertIn(SLUG, self.store.toa_soan_deleted_stories())

    def test_n8_deleted_section_only_when_n_positive(self):
        self._story(ledger=False)
        cookie, csrf = self.login()
        # N=0: khong co dong loc, khong co section #da-xoa.
        resp = self.get("/toa-soan", cookie)
        body = resp.body.decode("utf-8")
        self.assertNotIn("Đã xóa", body)
        self.assertNotIn('id="da-xoa"', body)
        # N=1: co dong loc + section.
        resp = self.post("/toa-soan/%s/xoa" % SLUG, cookie, csrf,
                         {"reason": "truyen thu", "confirm": "yes"})
        self.assertEqual(resp.status, 302)
        resp = self.get("/toa-soan", cookie)
        body = resp.body.decode("utf-8")
        self.assertIn("Đã xóa (1)", body)
        self.assertIn('id="da-xoa"', body)
        # Khoi phuc xong (N=0 lai): muc bien mat.
        resp = self.post("/toa-soan/%s/khoi-phuc" % SLUG, cookie, csrf)
        self.assertEqual(resp.status, 302)
        resp = self.get("/toa-soan", cookie)
        body = resp.body.decode("utf-8")
        self.assertNotIn("Đã xóa", body)
        self.assertNotIn('id="da-xoa"', body)


if __name__ == "__main__":
    unittest.main()
