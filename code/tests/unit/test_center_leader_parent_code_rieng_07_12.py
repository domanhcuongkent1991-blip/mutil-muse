#!/usr/bin/env python3
"""Test parent_code rieng cho tung viec con (07/12/2026).

Goc: hub chong trung theo client_key = sha(parent_code|tai
khoan) nen 1 viec me chi tao duoc 1 viec con cho 1 tai khoan voi
cung parent_code; viec con C002 cho muse-1992-a bi 409
client_key_conflict ca 5 lan thu vi dung chung parent_code voi
C001. Cach tam: moi chuong 1 parent_code rieng
(<ma-viec-me>-c001/-c002/...), parent_task_id van la viec me.

Sau sua: create_child_tasks nhan parent_code rieng theo tung
viec con qua khoa ``parent_code`` trong dict con (mac dinh dung
parent_code chung cua dot — tuong thich cu); CLI nhan 1
--parent-code moi lan goi (goi rieng tung chuong).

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

import center_leader  # noqa: E402
import center_plan  # noqa: E402

PARENT = "t-453b53bed654"
WRITER = "muse-1992-a"
CONFIG = {"account_id": "muse-chinh"}


def _post_ok(task_id):
    def post_fn(config, payload):
        return 200, {"task_id": task_id, "duplicate": False}, None

    return post_fn


class ParentCodeRiengTest(unittest.TestCase):
    def test_same_parent_code_same_account_same_key(self):
        """Chay lai cung parent_code + tai khoan thi trung khoa
        (an toan thu lai — khong sinh viec trung)."""
        key1 = center_leader.child_client_key(PARENT, WRITER)
        key2 = center_leader.child_client_key(PARENT, WRITER)
        self.assertEqual(key1, key2)

    def test_distinct_parent_codes_distinct_keys(self):
        """Moi chuong 1 parent_code rieng -> khoa chong trung khac
        nhau, hub khong dedupe nham."""
        keys = {
            center_leader.child_client_key(
                "%s-c%03d" % (PARENT, index), WRITER)
            for index in (1, 2, 3)}
        self.assertEqual(len(keys), 3)

    def test_batch_per_child_parent_code(self):
        """Tao lo 3 chuong cho cung 1 tai khoan: moi viec con mang
        parent_code rieng, parent_task_id giong nhau la viec me."""
        calls = []

        def post_fn(config, payload):
            calls.append(dict(payload))
            return 200, {"task_id": "t-0000000000%02d" % len(calls),
                         "duplicate": False}, None

        children = [
            {"title": "TOASOAN ma-dao-vi-mach C001",
             "body": "Viet chuong 1", "assignee": WRITER,
             "parent_code": "%s-c001" % PARENT},
            {"title": "TOASOAN ma-dao-vi-mach C002",
             "body": "Viet chuong 2", "assignee": WRITER,
             "parent_code": "%s-c002" % PARENT},
            {"title": "TOASOAN ma-dao-vi-mach C003",
             "body": "Viet chuong 3", "assignee": WRITER,
             "parent_code": "%s-c003" % PARENT},
        ]
        results = center_leader.create_child_tasks(
            CONFIG, PARENT, children, post_fn=post_fn,
            sleep_fn=lambda seconds: None, pace_seconds=0,
            parent_task_id=PARENT)
        self.assertEqual(len(results), 3)
        self.assertEqual(len({call["client_key"] for call in calls}), 3)
        self.assertTrue(all(
            call["parent_task_id"] == PARENT for call in calls))
        self.assertEqual(
            [call["client_key"] for call in calls],
            [center_leader.child_client_key(
                "%s-c%03d" % (PARENT, index), WRITER)
             for index in (1, 2, 3)])

    def test_batch_without_override_keeps_shared_key(self):
        """Khong ghi parent_code rieng: ca lo dung chung khoa cu
        (hanh vi cu — day chinh la cai bay 409 khi 2 viec con cung
        tai khoan; test nay ghim lai de ai doi cung thay)."""
        calls = []

        def post_fn(config, payload):
            calls.append(dict(payload))
            return 200, {"task_id": "t-0000000000%02d" % len(calls),
                         "duplicate": False}, None

        children = [
            {"title": "C001", "body": "x", "assignee": WRITER},
            {"title": "C002", "body": "x", "assignee": WRITER},
        ]
        center_leader.create_child_tasks(
            CONFIG, PARENT, children, post_fn=post_fn,
            sleep_fn=lambda seconds: None, pace_seconds=0,
            parent_task_id=PARENT)
        self.assertEqual(len({call["client_key"] for call in calls}), 1)

    def test_batch_mixed_override_and_default(self):
        """Tron: viec con co parent_code rieng thi dung khoa rieng,
        viec con khong ghi thi dung khoa chung cua dot."""
        calls = []

        def post_fn(config, payload):
            calls.append(dict(payload))
            return 200, {"task_id": "t-0000000000%02d" % len(calls),
                         "duplicate": False}, None

        children = [
            {"title": "C001", "body": "x", "assignee": WRITER,
             "parent_code": "%s-c001" % PARENT},
            {"title": "KIEM-LO", "body": "x",
             "assignee": "muse-buikhatnhu"},
        ]
        center_leader.create_child_tasks(
            CONFIG, PARENT, children, post_fn=post_fn,
            sleep_fn=lambda seconds: None, pace_seconds=0,
            parent_task_id=PARENT)
        self.assertEqual(
            calls[0]["client_key"],
            center_leader.child_client_key(
                "%s-c001" % PARENT, WRITER))
        self.assertEqual(
            calls[1]["client_key"],
            center_leader.child_client_key(PARENT, "muse-buikhatnhu"))

    def test_cli_per_chapter_parent_code(self):
        """CLI goi rieng tung chuong voi --parent-code cua chuong
        do: client_key theo parent_code rieng, so ke hoach ghi
        theo dung parent_code do."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            body_file = root / "body.txt"
            body_file.write_text("Viet chuong 2",
                                 encoding="utf-8")
            seen = []

            def post_fn(config, payload):
                seen.append(dict(payload))
                return 200, {"task_id": "t-0000000000c2",
                             "duplicate": False}, None

            def loader(_root):
                return {"muse-chinh": CONFIG}

            code = center_leader.run_cli(
                ["--root", str(root), "--account-id", "muse-chinh",
                 "--parent-code", "%s-c002" % PARENT,
                 "--assignee", WRITER,
                 "--title", "TOASOAN ma-dao-vi-mach C002",
                 "--body-file", str(body_file),
                 "--parent-task-id", PARENT],
                post_fn=post_fn, config_loader=loader)
            self.assertEqual(code, 0)
            self.assertEqual(len(seen), 1)
            self.assertEqual(
                seen[0]["client_key"],
                center_leader.child_client_key(
                    "%s-c002" % PARENT, WRITER))
            self.assertEqual(seen[0]["parent_task_id"], PARENT)
            plan = center_plan.load_plan(root, "%s-c002" % PARENT)
            self.assertEqual(
                [child["task_id"] for child in plan["children"]],
                ["t-0000000000c2"])


if __name__ == "__main__":
    unittest.main()
