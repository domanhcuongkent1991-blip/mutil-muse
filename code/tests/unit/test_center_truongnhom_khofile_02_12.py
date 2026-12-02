#!/usr/bin/env python3
"""Goi truong nhom + kho file + noi gioi han 200 MB (02/12/2026)."""
import json
import tempfile
import unittest
from pathlib import Path

from pc.center import center_store as store_mod
from pc.ui import ui_pages

DUE = "2026-12-10T12:00:00+07:00"
DUE_EARLY = "2026-12-05T12:00:00+07:00"
DUE_LATE = "2026-12-20T12:00:00+07:00"


class TestTruongNhomKhoFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "ui-config").mkdir(parents=True)
        (self.root / "ui-config" / "accounts.json").write_text(json.dumps({
            "accounts": {
                "muse-1996": {"display_name": "1996",
                              "center_participating": True},
                "muse-1992-a": {"display_name": "1992a",
                                "center_participating": True},
            }}))
        self.store = store_mod.CenterStore(self.root)

    def _parent(self):
        task, _dup = self.store.create_task(
            "owner", "Viec me", "noi dung me", "khac",
            ["muse-1996"], DUE, "ck-parent-1",
            leader_account="muse-1996")
        return task

    def test_leader_task_and_child_flow(self):
        parent = self._parent()
        self.assertEqual(parent["leader_account"], "muse-1996")
        self.assertIsNone(parent["parent_task_id"])
        child, _dup = self.store.create_task(
            "muse-1996", "Viec con", "noi dung con", "khac",
            ["muse-1992-a"], DUE_EARLY, "ck-child-1",
            parent_task_id=parent["task_id"])
        self.assertEqual(child["parent_task_id"], parent["task_id"])
        self.assertEqual(child["assigned_from"], "muse-1996")
        # Chay lai cung client_key khong sinh viec trung.
        again, dup = self.store.create_task(
            "muse-1996", "Viec con", "noi dung con", "khac",
            ["muse-1992-a"], DUE_EARLY, "ck-child-1",
            parent_task_id=parent["task_id"])
        self.assertTrue(dup)
        self.assertEqual(again["task_id"], child["task_id"])

    def test_leader_validation(self):
        # Truong nhom phai la nguoi nhan duy nhat cua viec me.
        with self.assertRaises(store_mod.CenterError) as ctx:
            self.store.create_task(
                "owner", "Me", "x", "khac",
                ["muse-1996", "muse-1992-a"], DUE, "ck-bad-1",
                leader_account="muse-1996")
        self.assertEqual(ctx.exception.error, "bad_leader_account")
        parent = self._parent()
        # Han con vuot han me bi tu choi.
        with self.assertRaises(store_mod.CenterError) as ctx:
            self.store.create_task(
                "muse-1996", "Con", "x", "khac", ["muse-1992-a"],
                DUE_LATE, "ck-bad-2", parent_task_id=parent["task_id"])
        self.assertEqual(ctx.exception.error, "child_due_exceeds_parent")
        # Khong phai truong nhom cua me thi khong tao duoc viec con.
        with self.assertRaises(store_mod.CenterError) as ctx:
            self.store.create_task(
                "owner", "Con", "x", "khac", ["muse-1992-a"],
                DUE_EARLY, "ck-bad-3", parent_task_id=parent["task_id"])
        self.assertEqual(ctx.exception.error, "not_parent_leader")
        # Cam long truong nhom.
        with self.assertRaises(store_mod.CenterError) as ctx:
            self.store.create_task(
                "muse-1996", "Con", "x", "khac", ["muse-1992-a"],
                DUE_EARLY, "ck-bad-4", parent_task_id=parent["task_id"],
                leader_account="muse-1992-a")
        self.assertEqual(ctx.exception.error, "nested_leader_forbidden")

    def test_child_cap(self):
        parent = self._parent()
        for index in range(store_mod.MAX_CHILD_TASKS):
            self.store.create_task(
                "muse-1996", "Con %d" % index, "x", "khac",
                ["muse-1992-a"], DUE_EARLY, "ck-cap-%d" % index,
                parent_task_id=parent["task_id"])
        with self.assertRaises(store_mod.CenterError) as ctx:
            self.store.create_task(
                "muse-1996", "Con thua", "x", "khac", ["muse-1992-a"],
                DUE_EARLY, "ck-cap-over",
                parent_task_id=parent["task_id"])
        self.assertEqual(ctx.exception.error, "child_cap_reached")

    def test_create_form_has_leader_radio(self):
        html = ui_pages.center_create_form_html(
            [("muse-1996", "1996")], "csrf-x")
        self.assertIn('name="leader_account"', html)
        self.assertIn("Trưởng nhóm (tùy chọn)", html)

    def test_file_store_list_search_delete(self):
        meta1 = self.store.save_file("muse-1996", "bao-cao.txt", b"abc")
        meta2 = self.store.save_file("muse-1992-a", "anh.png", b"defg")
        self.store.append_message(
            "muse-1996", "hoi", None, None, "gui file",
            "m-0123456789ab", file_id=meta1["file_id"], room="chung")
        rows = self.store.list_files()
        self.assertEqual(len(rows), 2)
        by_id = {row["file_id"]: row for row in rows}
        self.assertEqual(by_id[meta1["file_id"]]["room"], "chung")
        self.assertEqual(by_id[meta1["file_id"]]["uploaded_by"],
                         "muse-1996")
        html = ui_pages.center_files_page_html(
            rows, "csrf-x", {"muse-1996": "1996"}, query="bao-cao")
        self.assertIn("bao-cao.txt", html)
        self.assertNotIn("anh.png", html)
        result = self.store.delete_files_owner(
            [meta1["file_id"], meta2["file_id"], "f-000000000000"])
        self.assertEqual(len(result["deleted"]), 2)
        self.assertEqual(len(result["missing"]), 1)
        rows2 = {row["file_id"]: row for row in self.store.list_files()}
        self.assertTrue(rows2[meta1["file_id"]]["deleted"])

    def test_delete_file_blocked_by_open_task(self):
        parent = self._parent()
        meta = self.store.save_file("muse-1996", "giao-viec.txt", b"abc")
        self.store.append_message(
            "muse-1996", "bao-cao", None, parent["task_id"], "kem file",
            "m-0123456789ac", file_id=meta["file_id"], room="chung")
        with self.assertRaises(store_mod.CenterError) as ctx:
            self.store.delete_file_owner(meta["file_id"])
        self.assertEqual(ctx.exception.error, "open_task_file")

    def test_limits_200mb(self):
        self.assertEqual(store_mod.MAX_FILE_BYTES, 200 * 1024 * 1024)
        self.assertEqual(store_mod.MAX_FILE_STORE_BYTES,
                         4 * 1024 * 1024 * 1024)
        # Gia lap kich thuoc nho qua hang so tam: file vuot tran bi
        # tu choi, file dung tran qua duoc.
        old = store_mod.MAX_FILE_BYTES
        store_mod.MAX_FILE_BYTES = 4
        try:
            meta = self.store.save_file("owner", "ok.bin", b"1234")
            self.assertEqual(meta["file_size"], 4)
            with self.assertRaises(store_mod.CenterError) as ctx:
                self.store.save_file("owner", "big.bin", b"12345")
            self.assertEqual(ctx.exception.error, "file_too_large")
        finally:
            store_mod.MAX_FILE_BYTES = old


    def test_file_store_dir_change_keeps_old_files(self):
        old_meta = self.store.save_file("owner", "cu.txt", b"old")
        new_dir = self.root / "kho-moi"
        new_dir.mkdir()
        clean, error = store_mod.validate_center_config_updates(
            {"file_store_dir": str(new_dir)})
        self.assertIsNone(error)
        store_mod.save_center_config(self.root, clean)
        # File moi vao duong dan da chon.
        new_meta = self.store.save_file("owner", "moi.txt", b"new!")
        self.assertEqual(
            self.store.file_bytes_path(new_meta["file_id"]).parent,
            new_dir)
        # File cu van tai duoc (doc bytes + meta qua duong cu).
        self.assertEqual(
            self.store.file_bytes_path(old_meta["file_id"]).read_bytes(),
            b"old")
        self.assertIsNotNone(self.store.get_file_meta(old_meta["file_id"]))
        rows = {row["file_id"]: row for row in self.store.list_files()}
        self.assertIn(old_meta["file_id"], rows)
        self.assertIn(new_meta["file_id"], rows)
        # Xoa file cu van duoc.
        self.store.delete_file_owner(old_meta["file_id"])
        self.assertTrue(
            self.store.get_file_meta(old_meta["file_id"])["deleted"])
        # Duong dan khong ton tai bi tu choi khi luu cau hinh.
        _clean, error = store_mod.validate_center_config_updates(
            {"file_store_dir": str(self.root / "khong-co")})
        self.assertIsNotNone(error)


if __name__ == "__main__":
    unittest.main()
