#!/usr/bin/env python3
import json
import tempfile
import unittest
from pathlib import Path

from pc.center import center_store as store_mod
from pc.ui import ui_pages


class TestDocDanXoa(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "ui-config").mkdir(parents=True)
        (self.root / "ui-config" / "accounts.json").write_text(json.dumps({
            "accounts": {"muse-chinh": {"display_name": "Chinh",
                                         "center_participating": True}}}))
        self.store = store_mod.CenterStore(self.root)

    def _msg(self, body, key):
        return self.store.append_message(
            "owner", "hoi", None, None, body, key, room="chung")

    def test_feed_uses_index_and_delete_hides_message(self):
        first = self._msg("tin mot", "m-0123456789ab")
        self._msg("tin hai", "m-0123456789ac")
        feed, latest, _floor = self.store.get_feed(0, limit=10, room="chung")
        self.assertEqual(len(feed), 2)
        self.assertTrue(self.store.event_index_path.exists())
        seq = feed[0]["seq"]
        self.store.delete_message(seq=seq)
        feed2, latest2, _ = self.store.get_feed(0, limit=10, room="chung")
        kinds = [item["kind"] for item in feed2]
        self.assertIn("message_deleted", kinds)
        self.assertEqual([i["seq"] for i in feed2 if i["kind"] == "message"],
                         [feed[1]["seq"]])
        self.assertGreater(latest2, latest)
        self.assertEqual(self.store.room_unread_counts().get("chung", 0), 0)

    def test_delete_file_marks_deleted(self):
        meta = self.store.save_file("owner", "a.txt", b"abc")
        self.store.delete_file_owner(meta["file_id"])
        got = self.store.get_file_meta(meta["file_id"])
        self.assertTrue(got["deleted"])
        self.assertFalse(self.store.file_bytes_path(meta["file_id"]).exists())

    def test_archive_terminal_tasks_removes_closed_only(self):
        tasks = {
            "t-aaaaaaaaaaaa": {"task_id": "t-aaaaaaaaaaaa",
                               "status": "da-xac-nhan", "title": "xong"},
            "t-bbbbbbbbbbbb": {"task_id": "t-bbbbbbbbbbbb",
                               "status": "huy", "title": "huy"},
            "t-cccccccccccc": {"task_id": "t-cccccccccccc",
                               "status": "dang-lam", "title": "mo"},
        }
        with self.store._locked():
            self.store._write_tasks_locked(tasks)
        result = self.store.archive_terminal_tasks()
        self.assertEqual(result["tasks_archived"], 2)
        self.assertEqual(result["tasks_remaining"], 1)
        self.assertEqual(list(self.store.list_tasks()), ["t-cccccccccccc"])
        archive_lines = (
            self.store.archive_dir / result["archive_file"]
        ).read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(archive_lines), 2)
        feed, _latest, _floor = self.store.get_feed(0, limit=10)
        archived = [i for i in feed if i["kind"] == "task_archived"]
        self.assertEqual(len(archived), 2)

    def test_center_fragment_delete_done_button(self):
        health = {"accounts": 1, "open_tasks": 0, "overdue_tasks": 0}
        html = ui_pages.center_fragment_html(
            [], [], health, {}, {}, 0,
            csrf_token="tok", done_task_count=3)
        self.assertIn("Xóa việc đã xong (3)", html)
        self.assertIn('action="/api/archive-terminal-tasks"', html)
        html0 = ui_pages.center_fragment_html(
            [], [], health, {}, {}, 0,
            csrf_token="tok", done_task_count=0)
        self.assertNotIn("Xóa việc đã xong", html0)

    def test_reset_archives_files_and_keeps_seq(self):
        meta = self.store.save_file("owner", "a.txt", b"abc")
        self._msg("tin", "m-0123456789ab")
        before = self.store.latest_seq()
        result = self.store.reset_messages_and_files()
        self.assertEqual(self.store.latest_seq(), before)
        self.assertFalse(self.store.file_bytes_path(meta["file_id"]).exists())
        archives = list(self.store.archive_dir.glob("files-reset-*/*"))
        self.assertTrue(archives)


if __name__ == "__main__":
    unittest.main()
