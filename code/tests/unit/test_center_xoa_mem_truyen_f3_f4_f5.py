# -*- coding: utf-8 -*-
"""Test cho cum F3/F4/F5 (phan bien dot 2, 08/12/2026) — THIET-KE.md §14.

DONGBANG cay viec khi truyen da xoa mem (ma loi moi: story_deleted, 409).

- F3: chan tao viec con / duyet cong o tang store.
- F4: banner + chan doi trang thai / doi han + khong tinh qua han
  o tab Trung tam.
- F5: an viec thuoc truyen da xoa khoi muc "Chua nhan dien" o
  danh sach Toa soan.

Tai su dung StoreFixture / UiFixture / _StoryHelper cua file test
1.5.0 (nap theo duong dan tuong doi de chay duoc ca duoi
``python -m unittest discover`` lan chay truc tiep file).
"""

import importlib.util
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pc.center import center_store as store_mod
from pc.center import toa_soan_reader as reader
from pc.ui import ui_store as ui_store_mod

_BASE = importlib.util.spec_from_file_location(
    "_t15_base",
    Path(__file__).with_name("test_center_xoa_mem_truyen_1_5_0.py"))
_t15 = importlib.util.module_from_spec(_BASE)
_BASE.loader.exec_module(_t15)
StoreFixture = _t15.StoreFixture
UiFixture = _t15.UiFixture
_StoryHelper = _t15._StoryHelper
SLUG = _t15.SLUG
TITLE = _t15.TITLE
DUE_FUT = _t15.DUE_FUT

DUE_PAST = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
DUE_FUT_5D = (datetime.now(timezone.utc) + timedelta(days=5)).isoformat()


def _due_raw_saigon(iso_text):
    """Render han da luu sang dinh dang datetime-local gio Saigon
    (nhu form UI hien) — de POST /update gui lai dung han cu."""
    return datetime.fromisoformat(iso_text).astimezone(
        timezone(timedelta(hours=7))).strftime("%Y-%m-%dT%H:%M")


class _DeletedStoryMixin:
    """Chuan bi 1 truyen (me + chuong C001 + file FINAL) roi xoa mem."""

    def _deleted_story(self, key="ck-del-f3"):
        parent, chapter, _final = self._story(ledger=False)
        self._delete_story(key=key)
        return parent, chapter

    def _tree_with_overdue(self):
        """Truyen (me + chuong C001 + chuong C002 qua han) + 1 viec
        song qua han. Chuong qua han tao truc tiep voi han qua khu
        qua create_task (update_task tu choi han qua khu)."""
        parent, c001, _final = self._story(ledger=False)
        c002, _dup = self.store.create_task(
            "muse-chinh", "TOASOAN %s C002 VIET" % SLUG, "Viet",
            "viet", ["muse-phu"], DUE_PAST, self._key(),
            parent_task_id=parent["task_id"])
        live_task, _dup = self.store.create_task(
            "muse-chinh", "Viec song qua han", "Viet", "viet",
            ["muse-phu"], DUE_PAST, self._key())
        return parent, c001, c002, live_task

    def _assert_story_deleted(self, fn, *args, **kwargs):
        """fn phai bi chan 409 story_deleted."""
        with self.assertRaises(store_mod.CenterError) as ctx:
            fn(*args, **kwargs)
        exc = ctx.exception
        self.assertEqual(exc.http_status, 409)
        self.assertEqual(exc.error, "story_deleted")


class TestF3FreezeStore(StoreFixture, _StoryHelper, _DeletedStoryMixin):
    """F3 — dong bang cay viec o tang store."""

    def test_create_child_under_deleted_parent_409(self):
        parent, _chapter = self._deleted_story()
        self._assert_story_deleted(
            self.store.create_task,
            "muse-chinh", "TOASOAN %s C002 VIET" % SLUG, "Viet",
            "viet", ["muse-phu"], DUE_FUT, self._key(),
            parent_task_id=parent["task_id"])

    def test_create_plain_child_under_deleted_parent_409(self):
        """Viec con ten tu do (khong khop mau truyen) van bi chan
        vi parent_task_id nam trong cay da xoa."""
        parent, _chapter = self._deleted_story()
        self._assert_story_deleted(
            self.store.create_task,
            "muse-chinh", "Viec linh tinh", "Viet", "viet",
            ["muse-phu"], DUE_FUT, self._key(),
            parent_task_id=parent["task_id"])

    def test_create_gate_by_title_while_deleted_409(self):
        _parent, _chapter = self._deleted_story()
        for code in ("A", "B", "C"):
            self._assert_story_deleted(
                self.store.create_task,
                "owner", "TOASOAN %s CONG-%s" % (SLUG, code), "Duyet",
                "viet", ["muse-chinh"], DUE_FUT, self._key())

    def test_change_status_on_existing_tree_tasks_409(self):
        """Viec da tao TRUOC luc xoa (chuong, cong, me) deu khong
        doi duoc trang thai sau khi xoa."""
        parent, chapter, _final = self._story(ledger=False)
        gate = self._gate_waiting("A")
        self._delete_story(key="ck-del-status")
        for task, caller, role in (
                (chapter, "muse-phu", "assigned_to"),
                (gate, "muse-chinh", "assigned_to"),
                (parent, "muse-chinh", "assigned_to")):
            self._assert_story_deleted(
                self.store.change_status, task["task_id"], "da-nhan",
                caller, role, "", self._key())

    def test_gate_approval_blocked_after_delete(self):
        """Cong A/B/C da tao va da-bao-xong TRUOC luc xoa van khong
        duyet duoc sau khi xoa (bug goc F3: duyet cong C luc dang
        xoa -> khoi phuc xong ket o gate_c)."""
        parent, chapter, _final = self._story(ledger=False)
        gate_a = self._gate_waiting("A")
        gate_b = self._gate_waiting("B")
        gate_c = self._gate_waiting("C")
        self._delete_story(key="ck-del-gate")
        for gate in (gate_a, gate_b, gate_c):
            self._assert_story_deleted(
                self.store.change_status, gate["task_id"],
                "da-xac-nhan", "owner", "owner", "", self._key())
        # Khoi phuc: cong van o da-bao-xong (khong bi duyet len
        # trong luc xoa) nen xoa lai duoc ngay — dung bug goc
        # (khoi phuc xong ket o gate_c nen khong xoa lai duoc).
        self.store.restore_story(SLUG, "owner", "owner",
                                 client_key="ck-restore-gate")
        self._delete_story(key="ck-del-gate-2")
        # Khoi phuc lan nua: duyet cong lai duoc binh thuong.
        self.store.restore_story(SLUG, "owner", "owner",
                                 client_key="ck-restore-gate-2")
        for gate in (gate_a, gate_b, gate_c):
            task, dup = self.store.change_status(
                gate["task_id"], "da-xac-nhan", "owner", "owner",
                "", self._key())
            self.assertEqual(task["status"], "da-xac-nhan")

    def test_tag_child_title_409_and_message_still_saved(self):
        """Tag TOASOAN <slug> C002 VIET trong tin owner -> 409;
        tin van luu (khong mat tin)."""
        _parent, _chapter = self._deleted_story()
        msg_id = "m-%012x" % 9001
        body = ("TOASOAN %s C002 VIET\n@muse-phu viet chuong 2"
                % SLUG)
        with self.assertRaises(store_mod.CenterError) as ctx:
            self.store.create_task_from_tag(
                "owner", body, msg_id, ["muse-phu"])
        self.assertEqual(ctx.exception.error, "story_deleted")
        self.assertEqual(ctx.exception.http_status, 409)
        msg, _dup = self.store.append_message(
            "owner", "hoi", None, None, body, msg_id,
            client_key=self._key())
        self.assertEqual(msg["msg_id"], msg_id)
        tasks = [t for t in self.store.list_tasks().values()
                 if t.get("source_msg_id") == msg_id]
        self.assertEqual(tasks, [])

    def test_restore_unfreezes_tree(self):
        parent, _chapter = self._deleted_story()
        self.store.restore_story(SLUG, "owner", "owner",
                                 client_key="ck-restore-f3")
        task, _dup = self.store.create_task(
            "muse-chinh", "TOASOAN %s C002 VIET" % SLUG, "Viet",
            "viet", ["muse-phu"], DUE_FUT, self._key(),
            parent_task_id=parent["task_id"])
        self.assertEqual(task["title"], "TOASOAN %s C002 VIET" % SLUG)

    def test_unrelated_story_unaffected(self):
        """Truyen khac dang song van tao con / doi trang thai
        binh thuong trong luc truyen nay dang xoa."""
        _parent, chapter = self._deleted_story()
        other_slug = "truyen-khac"
        other_parent = self._task2(
            "owner", "TOASOAN %s | Truyen khac" % other_slug,
            "Gian khung", ["muse-chinh"], leader="muse-chinh")
        task = self._task2(
            "muse-chinh", "TOASOAN %s C001 VIET" % other_slug,
            "Viet", ["muse-phu"], parent=other_parent["task_id"])
        self.assertEqual(task["parent_task_id"], other_parent["task_id"])
        # Chuong thuoc cay DA XOA van bi chan (doi chung am).
        self._assert_story_deleted(
            self.store.change_status, chapter["task_id"], "da-nhan",
            "muse-phu", "assigned_to", "", self._key())

    def test_delete_task_cleanup_still_allowed(self):
        """Duong don cay tu la len goc de toi purge van mo."""
        _parent, chapter = self._deleted_story()
        task, _dup = self.store.delete_task(
            chapter["task_id"], "muse-phu", "assigned_from", "don",
            client_key=self._key())
        self.assertEqual(task["status"], "da-xoa")

    def test_status_replay_before_delete_returns_duplicate(self):
        """Replay yeu cau doi trang thai TRUOC luc xoa (cung
        client_key) van tra duplicate, khong 409."""
        _parent, chapter, _final = self._story(ledger=False)
        # Chuong duoc da-nhan truoc luc xoa bang key rieng.
        key = self._key()
        task, dup = self.store.change_status(
            chapter["task_id"], "da-nhan", "muse-phu",
            "assigned_to", "", key)
        self.assertFalse(dup)
        self.assertEqual(task["status"], "da-nhan")
        self._delete_story(key="ck-del-replay-2")
        task2, dup2 = self.store.change_status(
            chapter["task_id"], "da-nhan", "muse-phu",
            "assigned_to", "", key)
        self.assertTrue(dup2)
        self.assertEqual(task2["status"], "da-nhan")

    def test_set_due_blocked_but_title_edit_allowed(self):
        """Doi han -> 409; sua title giu han (tron-phut nhu form
        UI) -> 200; doi han that su (+5 ngay, +1 phut) -> 409."""
        _parent, chapter = self._deleted_story()
        self._assert_story_deleted(
            self.store.set_task_due, chapter["task_id"], DUE_FUT_5D,
            by="owner", allow_change=True)
        trunc = datetime.fromisoformat(
            chapter["due_at"]).replace(
                second=0, microsecond=0).isoformat()
        task, _dup = self.store.update_task(
            chapter["task_id"], "owner", "owner",
            {"title": "TOASOAN %s C001 VIET sua" % SLUG,
             "body": "Viet", "due_at": trunc},
            note=None, client_key=self._key())
        self.assertIn("sua", task["title"])
        self._assert_story_deleted(
            self.store.update_task, chapter["task_id"], "owner",
            "owner", {"due_at": DUE_FUT_5D}, note=None,
            client_key=self._key())
        one_min = (datetime.fromisoformat(chapter["due_at"])
                   + timedelta(minutes=1)).isoformat()
        self._assert_story_deleted(
            self.store.update_task, chapter["task_id"], "owner",
            "owner", {"due_at": one_min}, note=None,
            client_key=self._key())


class TestF4CenterTab(StoreFixture, _StoryHelper, _DeletedStoryMixin):
    """F4 — tab Trung tam: banner, chan thao tac, khong tinh qua han."""

    def test_center_health_excludes_deleted_tree(self):
        parent, c001, c002, live = self._tree_with_overdue()
        health = self.store.center_health()
        self.assertEqual(health["open_tasks"], 4)
        self.assertEqual(health["overdue_tasks"], 2)
        self._delete_story(key="ck-del-health")
        health = self.store.center_health()
        self.assertEqual(health["open_tasks"], 1)
        self.assertEqual(health["overdue_tasks"], 1)

    def test_count_center_tasks_by_account_excludes(self):
        parent, c001, c002, live = self._tree_with_overdue()
        tasks = list(self.store.list_tasks().values())
        counts = ui_store_mod.count_center_tasks_by_account(
            tasks, now=time.time())
        self.assertEqual(counts["muse-phu"]["open"], 3)
        self.assertEqual(counts["muse-phu"]["overdue"], 2)
        self._delete_story(key="ck-del-count")
        counts = ui_store_mod.count_center_tasks_by_account(
            tasks, now=time.time(),
            excluded_task_ids={parent["task_id"], c001["task_id"],
                               c002["task_id"]})
        self.assertEqual(counts.get("muse-phu", {}).get("open"), 1)
        self.assertEqual(counts.get("muse-phu", {}).get("overdue"), 1)
        # Mac dinh (None) = hanh vi cu, dem du.
        counts_all = ui_store_mod.count_center_tasks_by_account(
            tasks, now=time.time())
        self.assertEqual(counts_all["muse-phu"]["open"], 3)


class TestF4CenterUi(UiFixture, _StoryHelper, _DeletedStoryMixin):
    """F4 — giao dien: banner + an form + POST bi chan bang cau
    tieng Viet; sua title giu han van duoc."""

    def test_detail_banner_and_no_status_or_due_forms(self):
        parent, chapter = self._deleted_story()
        cookie, csrf = self.login()
        resp = self.get("/center/tasks/%s" % chapter["task_id"], cookie)
        self.assertEqual(resp.status, 200)
        body = resp.body.decode()
        self.assertIn("Truyện này đã xóa mềm", body)
        self.assertIn("/toa-soan/%s" % SLUG, body)
        self.assertNotIn(
            'action="/center/tasks/%s/status"' % chapter["task_id"],
            body)
        self.assertNotIn("#center-edit-due", body)
        self.assertNotIn("Quá hạn", body)

    def test_detail_live_task_has_forms(self):
        _parent, chapter, _final = self._story(ledger=False)
        cookie, _csrf = self.login()
        resp = self.get("/center/tasks/%s" % chapter["task_id"], cookie)
        self.assertEqual(resp.status, 200)
        body = resp.body.decode()
        self.assertNotIn("Truyện này đã xóa mềm", body)
        self.assertIn(
            'action="/center/tasks/%s/status"' % chapter["task_id"],
            body)

    def test_post_status_and_due_blocked_vietnamese(self):
        _parent, chapter = self._deleted_story()
        cookie, csrf = self.login()
        resp = self.post("/center/tasks/%s/status" % chapter["task_id"],
                         cookie, csrf,
                         {"to_status": "da-xac-nhan", "note": "x"})
        self.assertEqual(resp.status, 400)
        self.assertIn("thuộc truyện đã xóa mềm",
                      resp.body.decode())
        self.assertIn("khôi phục truyện", resp.body.decode())
        resp = self.post("/center/tasks/%s/due" % chapter["task_id"],
                         cookie, csrf, {"due_at": "2027-01-01T10:00"})
        self.assertEqual(resp.status, 400)
        self.assertIn("thuộc truyện đã xóa mềm",
                      resp.body.decode())

    def test_post_update_title_ok_due_change_blocked(self):
        _parent, chapter = self._deleted_story()
        cookie, csrf = self.login()
        # Sua title, gui lai han cu (gio Saigon) -> 302.
        resp = self.post("/center/tasks/%s/update" % chapter["task_id"],
                         cookie, csrf,
                         {"title": "TOASOAN %s C001 VIET sua" % SLUG,
                          "body": "Viet",
                          "due_at": _due_raw_saigon(chapter["due_at"]),
                          "note": ""})
        self.assertEqual(resp.status, 302, resp.body[:300])
        task = self.store.get_task(chapter["task_id"])
        self.assertIn("sua", task["title"])
        # Doi han that su -> 400 cau tieng Viet.
        resp = self.post("/center/tasks/%s/update" % chapter["task_id"],
                         cookie, csrf,
                         {"title": task["title"], "body": "Viet",
                          "due_at": "2027-01-01T10:00", "note": ""})
        self.assertEqual(resp.status, 400)
        self.assertIn("thuộc truyện đã xóa mềm",
                      resp.body.decode())

    def test_dashboard_fragment_chip_and_no_overdue_card(self):
        """Fragment Trung tam: dong viec thuoc cay da xoa co chip
        'Truyện đã xóa mềm', khong the qua-han; chi viec song qua
        han moi co the qua-han."""
        parent, c001, c002, live = self._tree_with_overdue()
        self._delete_story(key="ck-del-frag")
        cookie, csrf = self.login()
        resp = self.get("/", cookie, query={"tab": ["center"]})
        self.assertEqual(resp.status, 200)
        body = resp.body.decode()
        self.assertIn("Truyện đã xóa mềm", body)
        # Ca 3 viec trong cay (me + 2 chuong) deu co chip.
        self.assertEqual(body.count("Truyện đã xóa mềm"), 3)
        # Chi viec song qua han moi co the qua-han.
        self.assertEqual(body.count("task-card--overdue"), 1)


class TestF5Unrecognized(StoreFixture, _StoryHelper, _DeletedStoryMixin):
    """F5 — an viec thuoc truyen da xoa khoi 'Chua nhan dien'."""

    def _misnamed_setup(self):
        """Tao 2 muc sai (con ten tu do + cong sai nguoi nhan)
        LUC TRUYEN CONG SONG, roi tra ve (parent, chapter)."""
        parent, chapter, _final = self._story(ledger=False)
        self._task2("muse-chinh", "LAM-LINH-TINH", "Viet",
                    ["muse-phu"], parent=parent["task_id"])
        self._task2("owner", "TOASOAN %s CONG-A" % SLUG, "Duyet",
                    ["muse-phu"])
        return parent, chapter

    def test_unrecognized_lists_misnamed_while_live(self):
        self._misnamed_setup()
        snap = reader.list_stories(self.store.toa_soan_snapshot())
        self.assertEqual(snap["stories"][0]["slug"], SLUG)
        self.assertEqual(len(snap["unrecognized"]), 2)

    def test_deleted_tree_hidden_from_unrecognized(self):
        self._misnamed_setup()
        self._delete_story(key="ck-del-f5")
        snap = reader.list_stories(self.store.toa_soan_snapshot())
        self.assertEqual(snap["stories"], [])
        self.assertEqual(
            [d["slug"] for d in snap["deleted_stories"]], [SLUG])
        self.assertEqual(snap["unrecognized"], [])

    def test_unrecognized_file_of_deleted_story_hidden(self):
        parent, chapter, _final = self._story(ledger=False)
        # File co ten theo mau truyen nhung khong gan viec nao
        # -> muc file chua nhan dien luc song.
        self.store.save_file(
            "muse-chinh", "%s-chuong-002_v1_nhap.md" % SLUG,
            b"nhap chuong 2")
        snap = reader.list_stories(self.store.toa_soan_snapshot())
        self.assertEqual(
            len([u for u in snap["unrecognized"]
                 if u.get("kind") == "file"]), 1)
        self._delete_story(key="ck-del-f5-file")
        snap = reader.list_stories(self.store.toa_soan_snapshot())
        self.assertEqual(snap["unrecognized"], [])
        # Duong khoa FINAL (include_deleted=True) van thay cay.
        stories_full, _unrec = reader._analyze(
            self.store.toa_soan_snapshot(), include_deleted=True)
        self.assertIn(SLUG, stories_full)


class TestF3F4F5EndToEnd(UiFixture, _StoryHelper, _DeletedStoryMixin):
    """Lop 3 — luong lien mach: viet -> xoa -> bi chan o moi
    duong -> khoi phuc -> lam tiep duoc."""

    def test_full_flow(self):
        parent, chapter, _final = self._story(ledger=False)
        gate = self._gate_waiting("A")
        self._delete_story(key="ck-del-e2e")
        # Store: tao con, duyet cong, doi trang thai, doi han.
        cases = (
            (self.store.create_task,
             ("muse-chinh", "TOASOAN %s C002 VIET" % SLUG, "Viet",
              "viet", ["muse-phu"], DUE_FUT, self._key()), {}),
            (self.store.change_status,
             (gate["task_id"], "da-xac-nhan", "owner", "owner",
              "", self._key()), {}),
            (self.store.change_status,
             (chapter["task_id"], "da-nhan", "muse-phu",
              "assigned_to", "", self._key()), {}),
            (self.store.set_task_due,
             (chapter["task_id"], DUE_FUT_5D,),
             {"by": "owner", "allow_change": True}),
        )
        for fn, args, kwargs in cases:
            with self.assertRaises(store_mod.CenterError) as ctx:
                fn(*args, **kwargs)
            self.assertEqual(ctx.exception.error, "story_deleted")
        # UI: banner + POST chan; Toa soan: khong con muc chua
        # nhan dien.
        cookie, csrf = self.login()
        resp = self.get("/center/tasks/%s" % chapter["task_id"], cookie)
        self.assertIn("Truyện này đã xóa mềm", resp.body.decode())
        resp = self.post("/center/tasks/%s/status" % chapter["task_id"],
                         cookie, csrf,
                         {"to_status": "da-xac-nhan", "note": "x"})
        self.assertEqual(resp.status, 400)
        snap = reader.list_stories(self.store.toa_soan_snapshot())
        self.assertEqual(snap["unrecognized"], [])
        self.assertEqual(self.store.center_health()["open_tasks"], 0)
        # Khoi phuc: tao chuong 2 + duyet cong A duoc.
        self.store.restore_story(SLUG, "owner", "owner",
                                 client_key="ck-restore-e2e")
        task, _dup = self.store.create_task(
            "muse-chinh", "TOASOAN %s C002 VIET" % SLUG, "Viet",
            "viet", ["muse-phu"], DUE_FUT, self._key(),
            parent_task_id=parent["task_id"])
        self.assertEqual(task["status"], "moi")
        task2, _dup = self.store.change_status(
            gate["task_id"], "da-xac-nhan", "owner", "owner",
            "", self._key())
        self.assertEqual(task2["status"], "da-xac-nhan")


if __name__ == "__main__":
    unittest.main()
