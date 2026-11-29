#!/usr/bin/env python3
"""Test #11 dot A (21/11/2026): activity_feed + count_stats phai tinh
ca tin trung tam tu data/center/events.jsonl.

Quy tac dem (xem ui_store._center_incoming):
- chi row kind="message" (loai su kien he thong task_created /
  task_status / task_reassigned);
- chi tin cua tai khoan khac: bo tin cua "owner" (chieu di) va tin
  hub tu sinh (record source="hub");
- moi record kind (hoi / bao-cao / giao-viec / khac) deu tinh, vi
  tat ca deu hien bong bong o tab Chat;
- moc thoi gian: truong "at" cua row, du phong record "created_at";
- trung msg_id chi tinh 1 lan; tin trung tam khong nam trong queue
  bot nen khong the dem trung voi queue (2 dau ghi, 2 khong gian id
  rieng). unittest, stdlib-only."""

import json
import tempfile
import time
import unittest
from pathlib import Path

from pc.ui import ui_store

NOW = 1795262400.0  # 2026-11-21 12:00:00 UTC


def _iso(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(epoch))


def _queue_row(seq, epoch, text="tin bot"):
    return {
        "seq": seq,
        "received_at": _iso(epoch),
        "event_id": "ev%d" % seq,
        "record": {
            "chat_id": "chat1",
            "chat_title": "Nhóm 1",
            "sender_id": "s1",
            "sender_name": "Bạn A",
            "text": text,
            "event_id": "ev%d" % seq,
            "received_at": _iso(epoch),
        },
    }


def _center_row(seq, epoch, sender="muse-phu", kind="hoi",
                room="chung", body="tin trung tam", msg_id=None,
                source=None, row_kind="message"):
    record = {
        "schema_version": 1,
        "msg_id": msg_id or ("cmsg-%d" % seq),
        "from_account": sender,
        "to_account": None,
        "kind": kind,
        "task_id": None,
        "body": body,
        "file": None,
        "created_at": _iso(epoch),
        "report_role": None,
        "room": room,
        "mentions": [],
    }
    if source is not None:
        record["source"] = source
    return {
        "at": _iso(epoch),
        "kind": row_kind,
        "task_id": None,
        "msg_id": msg_id or ("cmsg-%d" % seq),
        "record": record,
        "seq": seq,
    }


class CenterFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "data" / "bot-a").mkdir(parents=True)
        (self.root / "data" / "center").mkdir(parents=True)

    def write_queue(self, bot_id, rows):
        (self.root / "data" / bot_id / "queue.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n"
                    for r in rows),
            encoding="utf-8")

    def write_events(self, rows):
        (self.root / "data" / "center" / "events.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n"
                    for r in rows),
            encoding="utf-8")

    def write_standard(self):
        """1 tin bot hom nay + 5 tin trung tam dem duoc hom nay
        (4 tin + 1 cap trung msg_id tinh 1 lan), 1 tin hom qua
        (chi tinh tuan), 1 tin 8 ngay truoc (chi hien feed), 3 dong
        loai tru (owner / hub / task_status)."""
        self.write_queue("bot-a", [_queue_row(1, NOW - 3600)])
        self.write_events([
            _center_row(1, NOW - 3600, sender="muse-phu",
                        kind="hoi", body="hoi mot"),
            _center_row(2, NOW - 1800, sender="muse-chinh",
                        kind="bao-cao", body="bao cao xong"),
            _center_row(3, NOW - 900, sender="muse-phu",
                        kind="giao-viec", body="giao viec moi"),
            _center_row(4, NOW - 300, sender="muse-chinh",
                        kind="hoi", room="dm:muse-phu",
                        body="hoi phong rieng"),
            _center_row(5, NOW - 600, sender="owner",
                        kind="hoi", body="tin cua chu nhan"),
            _center_row(6, NOW - 700, sender="muse-phu",
                        kind="hoi", body="tin hub tu sinh",
                        source="hub"),
            _center_row(7, NOW - 800, sender="muse-phu",
                        kind="hoi", body="su kien he thong",
                        row_kind="task_status"),
            _center_row(8, NOW - 36 * 3600, sender="muse-phu",
                        kind="hoi", body="tin hom qua"),
            _center_row(9, NOW - 8 * 86400, sender="muse-phu",
                        kind="hoi", body="tin 8 ngay truoc"),
            _center_row(10, NOW - 120, sender="muse-phu",
                        kind="hoi", body="tin trung lap",
                        msg_id="cmsg-dup"),
            _center_row(11, NOW - 60, sender="muse-phu",
                        kind="hoi", body="tin trung lap",
                        msg_id="cmsg-dup"),
        ])


class TestCenterTodayCount(CenterFixture):
    def test_today_in_counts_center_messages(self):
        self.write_standard()
        stats = ui_store.count_stats(self.root, ["bot-a"], now=NOW)
        # 1 tin bot + 5 tin trung tam hom nay (cap trung tinh 1).
        self.assertEqual(stats["today_in"], 6)

    def test_week_in_counts_yesterday_center_message(self):
        self.write_standard()
        stats = ui_store.count_stats(self.root, ["bot-a"], now=NOW)
        # Hom nay 6 + tin hom qua 1 (tin 8 ngay truoc ngoai tuan).
        self.assertEqual(stats["week_in"], 7)

    def test_owner_hub_and_system_events_not_counted(self):
        self.write_standard()
        stats = ui_store.count_stats(self.root, ["bot-a"], now=NOW)
        # Neu dem ca owner/hub/task_status thi today_in se la 9.
        self.assertEqual(stats["today_in"], 6)

    def test_missing_events_file_counts_bot_only(self):
        self.write_queue("bot-a", [_queue_row(1, NOW - 3600)])
        stats = ui_store.count_stats(self.root, ["bot-a"], now=NOW)
        self.assertEqual(stats["today_in"], 1)
        self.assertEqual(stats["week_in"], 1)


class TestCenterFeed(CenterFixture):
    def test_feed_lists_center_messages(self):
        self.write_standard()
        feed = ui_store.activity_feed(self.root, ["bot-a"], now=NOW)
        center_items = [i for i in feed if i["bot_id"] == "center"]
        # 5 tin hom nay + 1 hom qua + 1 tin 8 ngay truoc.
        self.assertEqual(len(center_items), 7)
        self.assertEqual(
            {i["text"] for i in center_items},
            {"hoi mot", "bao cao xong", "giao viec moi",
             "hoi phong rieng", "tin hom qua", "tin 8 ngay truoc",
             "tin trung lap"})
        self.assertTrue(all(i["kind"] == "in" for i in center_items))
        self.assertEqual(len(feed), 8)  # + 1 tin bot.

    def test_feed_excludes_owner_hub_and_system_events(self):
        self.write_standard()
        feed = ui_store.activity_feed(self.root, ["bot-a"], now=NOW)
        texts = {i["text"] for i in feed}
        self.assertNotIn("tin cua chu nhan", texts)
        self.assertNotIn("tin hub tu sinh", texts)
        self.assertNotIn("su kien he thong", texts)

    def test_duplicate_msg_id_listed_once(self):
        self.write_standard()
        feed = ui_store.activity_feed(self.root, ["bot-a"], now=NOW)
        dups = [i for i in feed if i.get("message_id") == "cmsg-dup"]
        self.assertEqual(len(dups), 1)

    def test_feed_newest_first(self):
        self.write_standard()
        feed = ui_store.activity_feed(self.root, ["bot-a"], now=NOW)
        stamps = [i["ts"] for i in feed]
        self.assertEqual(stamps, sorted(stamps, reverse=True))

    def test_direction_out_excludes_center(self):
        self.write_standard()
        feed = ui_store.activity_feed(self.root, ["bot-a"], now=NOW,
                                      direction="out")
        self.assertEqual(
            [i for i in feed if i["bot_id"] == "center"], [])

    def test_platform_filter_excludes_center(self):
        self.write_standard()
        feed = ui_store.activity_feed(self.root, ["bot-a"], now=NOW,
                                      platforms={"zalo"})
        self.assertEqual(
            [i for i in feed if i["bot_id"] == "center"], [])

    def test_platform_center_lists_only_center(self):
        self.write_standard()
        feed = ui_store.activity_feed(self.root, ["bot-a"], now=NOW,
                                      platforms={"center"})
        self.assertTrue(feed)
        self.assertTrue(all(i["bot_id"] == "center" for i in feed))

    def test_missing_events_file_feed_bot_only(self):
        self.write_queue("bot-a", [_queue_row(1, NOW - 3600)])
        feed = ui_store.activity_feed(self.root, ["bot-a"], now=NOW)
        self.assertEqual(len(feed), 1)
        self.assertEqual(feed[0]["bot_id"], "bot-a")


if __name__ == "__main__":
    unittest.main()
