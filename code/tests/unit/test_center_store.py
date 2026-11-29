#!/usr/bin/env python3
"""Test module store trung tam (pc/center/center_store.py) — chặng T1.

unittest, stdlib-only. Khong secret that: moi gia tri secret trong
test deu la mau gia dang ro rang ("TEST-FAKE-...").
"""

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pc.center import center_store as store_mod

DUE = "2026-11-25T10:00:00+07:00"
DUE_PAST = "2026-11-01T10:00:00+07:00"


def _accounts(root, participating=("muse-chinh", "muse-phu")):
    (root / "ui-config").mkdir(parents=True, exist_ok=True)
    data = {"accounts": {
        "muse-chinh": {"display_name": "Muse chinh",
                       "center_participating": "muse-chinh" in participating},
        "muse-phu": {"display_name": "Muse phu",
                     "center_participating": "muse-phu" in participating},
        "muse-ngoai": {"display_name": "Ngoai",
                       "center_participating": False},
    }}
    (root / "ui-config" / "accounts.json").write_text(
        json.dumps(data), encoding="utf-8")


def _secrets(root, account="muse-chinh"):
    (root / "secrets").mkdir(parents=True, exist_ok=True)
    (root / "secrets" / ("center-%s.fetch_secret" % account)).write_text(
        "TEST-FAKE-CENTER-FETCH-%s\n" % account.upper())
    (root / "secrets" / ("center-%s.push_secret" % account)).write_text(
        "TEST-FAKE-CENTER-PUSH-%s\n" % account.upper())


def _make_task(store, caller="muse-chinh", assigned_to="muse-phu",
               client_key="ck-1", title="Viec thu", due=DUE):
    return store.create_task(caller, title, "Noi dung viec", "nghien-cuu",
                             assigned_to, due, client_key)


class StoreFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        _accounts(self.root)
        _secrets(self.root, "muse-chinh")
        _secrets(self.root, "muse-phu")
        self.store = store_mod.CenterStore(self.root)

    def events(self):
        return self.store.read_events()

    def move_to_reported(self, task_id, client_prefix="st"):
        self.store.change_status(task_id, "da-nhan", "muse-phu",
                                 "assigned_to", None, client_prefix + "-1")
        self.store.change_status(task_id, "dang-lam", "muse-phu",
                                 "assigned_to", None, client_prefix + "-2")
        return self.store.change_status(
            task_id, "da-bao-xong", "muse-phu", "assigned_to", None,
            client_prefix + "-3")


class TestCreateTask(StoreFixture):
    def test_create_two_consecutive_seqs(self):
        task, duplicate = _make_task(self.store)
        self.assertFalse(duplicate)
        self.assertTrue(store_mod.TASK_ID_RE.match(task["task_id"]))
        self.assertEqual(task["status"], "moi")
        self.assertIsNone(task["seen_at"])
        events = self.events()
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["kind"], "task_created")
        self.assertEqual(events[0]["seq"] + 1, events[1]["seq"])
        self.assertEqual(events[1]["kind"], "message")
        self.assertEqual(events[1]["record"]["kind"], "giao-viec")
        self.assertEqual(events[1]["record"]["task_id"], task["task_id"])
        self.assertEqual(events[1]["record"]["body"], "Viec thu")

    def test_duplicate_same_client_key_returns_old_id(self):
        task, _ = _make_task(self.store)
        again, duplicate = _make_task(self.store)
        self.assertTrue(duplicate)
        self.assertEqual(again["task_id"], task["task_id"])
        self.assertEqual(len(self.events()), 2)

    def test_same_client_key_different_content_409(self):
        _make_task(self.store)
        with self.assertRaises(store_mod.CenterError) as cm:
            _make_task(self.store, title="Tieu de khac")
        self.assertEqual(cm.exception.http_status, 409)
        self.assertEqual(len(self.events()), 2)

    def test_orphan_repair_on_retry(self):
        task, _ = _make_task(self.store)
        # Gia lap chet giua chung: xoa dong tin giao-viec khoi log.
        events = self.events()
        kept = [row for row in events if row["kind"] != "message"]
        path = self.root / "data" / "center" / "events.jsonl"
        path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n"
                                for row in kept), encoding="utf-8")
        again, duplicate = _make_task(self.store)
        self.assertTrue(duplicate)
        self.assertEqual(again["task_id"], task["task_id"])
        rows = self.events()
        repaired = [row for row in rows
                    if row.get("orphan_repair") is True]
        self.assertEqual(len(repaired), 1)
        self.assertEqual(repaired[0]["record"]["kind"], "giao-viec")

    def test_self_assign_rejected(self):
        with self.assertRaises(store_mod.CenterError) as cm:
            _make_task(self.store, caller="muse-phu",
                       assigned_to="muse-phu")
        self.assertEqual(cm.exception.http_status, 400)
        self.assertEqual(cm.exception.error, "self_assign_forbidden")

    def test_missing_due_at_400(self):
        with self.assertRaises(store_mod.CenterError) as cm:
            self.store.create_task("muse-chinh", "T", "B", "app",
                                   "muse-phu", "", "ck-x")
        self.assertEqual(cm.exception.http_status, 400)
        self.assertEqual(cm.exception.error, "missing_due_at")

    def test_due_at_without_offset_400(self):
        with self.assertRaises(store_mod.CenterError) as cm:
            self.store.create_task("muse-chinh", "T", "B", "app",
                                   "muse-phu", "2026-11-25T10:00:00",
                                   "ck-x")
        self.assertEqual(cm.exception.error, "bad_due_at")

    def test_title_too_long_400(self):
        with self.assertRaises(store_mod.CenterError) as cm:
            _make_task(self.store, title="x" * 201)
        self.assertEqual(cm.exception.error, "title_too_long")

    def test_bad_kind_400(self):
        with self.assertRaises(store_mod.CenterError) as cm:
            self.store.create_task("muse-chinh", "T", "B", "la",
                                   "muse-phu", DUE, "ck-x")
        self.assertEqual(cm.exception.error, "bad_kind")


class TestTransitions(StoreFixture):
    def test_full_happy_path(self):
        task, _ = _make_task(self.store)
        task_id = task["task_id"]
        task, dup = self.store.change_status(
            task_id, "da-nhan", "muse-phu", "assigned_to", None, "k1")
        self.assertEqual((task["status"], dup), ("da-nhan", False))
        task, _ = self.store.change_status(
            task_id, "dang-lam", "muse-phu", "assigned_to", None, "k2")
        self.assertEqual(task["status"], "dang-lam")
        task, _ = self.store.change_status(
            task_id, "da-bao-xong", "muse-phu", "assigned_to", None, "k3")
        self.assertEqual(task["status"], "da-bao-xong")
        task, _ = self.store.change_status(
            task_id, "da-xac-nhan", "muse-chinh", "assigned_from", None,
            "k4")
        self.assertEqual(task["status"], "da-xac-nhan")
        self.assertEqual(len(task["history"]), 4)

    def test_wrong_transition_400_no_write(self):
        task, _ = _make_task(self.store)
        before = len(self.events())
        with self.assertRaises(store_mod.CenterError) as cm:
            self.store.change_status(task["task_id"], "da-xac-nhan",
                                     "muse-phu", "assigned_to", None, "k9")
        self.assertEqual(cm.exception.http_status, 400)
        self.assertEqual(cm.exception.error, "bad_transition")
        self.assertEqual(len(self.events()), before)
        self.assertEqual(self.store.get_task(task["task_id"])["status"],
                         "moi")

    def test_terminal_state_cannot_move(self):
        task, _ = _make_task(self.store)
        task_id = task["task_id"]
        self.store.change_status(task_id, "huy", "muse-chinh",
                                 "assigned_from", None, "k1")
        with self.assertRaises(store_mod.CenterError) as cm:
            self.store.change_status(task_id, "da-nhan", "muse-phu",
                                     "assigned_to", None, "k2")
        self.assertEqual(cm.exception.error, "bad_transition")

    def test_wrong_role_403_no_write(self):
        task, _ = _make_task(self.store)
        before = len(self.events())
        # Nguoi giao khong duoc tu danh dau da-nhan.
        with self.assertRaises(store_mod.CenterError) as cm:
            self.store.change_status(task["task_id"], "da-nhan",
                                     "muse-chinh", "assigned_from", None,
                                     "k9")
        self.assertEqual(cm.exception.http_status, 403)
        self.assertEqual(len(self.events()), before)
        # Tai khoan nhan khong duoc tu xac nhan xong.
        self.move_to_reported(task["task_id"])
        with self.assertRaises(store_mod.CenterError) as cm:
            self.store.change_status(task["task_id"], "da-xac-nhan",
                                     "muse-phu", "assigned_to", None, "k9")
        self.assertEqual(cm.exception.http_status, 403)

    def test_note_required_return_and_reject(self):
        task, _ = _make_task(self.store)
        task_id = task["task_id"]
        self.move_to_reported(task_id)
        with self.assertRaises(store_mod.CenterError) as cm:
            self.store.change_status(task_id, "dang-lam", "muse-chinh",
                                     "assigned_from", None, "r1")
        self.assertEqual(cm.exception.error, "note_required")
        task, _ = self.store.change_status(
            task_id, "dang-lam", "muse-chinh", "assigned_from",
            "Chua dat, lam lai phan 2", "r1")
        self.assertEqual(task["status"], "dang-lam")
        # Tu choi viec: assigned_to can note bat buoc.
        task2, _ = _make_task(self.store, client_key="ck-2")
        with self.assertRaises(store_mod.CenterError) as cm:
            self.store.change_status(task2["task_id"], "huy", "muse-phu",
                                     "assigned_to", None, "r2")
        self.assertEqual(cm.exception.error, "note_required")
        task2, _ = self.store.change_status(
            task2["task_id"], "huy", "muse-phu", "assigned_to",
            "Khong lam duoc vi thieu du lieu", "r2")
        self.assertEqual(task2["status"], "huy")
        # Nguoi giao huy thi khong can note.
        task3, _ = _make_task(self.store, client_key="ck-3")
        task3, _ = self.store.change_status(
            task3["task_id"], "huy", "muse-chinh", "assigned_from", None,
            "r3")
        self.assertEqual(task3["status"], "huy")

    def test_status_replay_idempotent_and_conflict(self):
        task, _ = _make_task(self.store)
        task_id = task["task_id"]
        task, dup = self.store.change_status(
            task_id, "da-nhan", "muse-phu", "assigned_to", None, "same")
        self.assertFalse(dup)
        before = len(self.events())
        task, dup = self.store.change_status(
            task_id, "da-nhan", "muse-phu", "assigned_to", None, "same")
        self.assertTrue(dup)
        self.assertEqual(task["status"], "da-nhan")
        self.assertEqual(len(self.events()), before)
        with self.assertRaises(store_mod.CenterError) as cm:
            self.store.change_status(task_id, "dang-lam", "muse-phu",
                                     "assigned_to", None, "same")
        self.assertEqual(cm.exception.http_status, 409)
        self.assertEqual(len(self.events()), before)


class TestMessagesAndReportRole(StoreFixture):
    def test_message_dedupe_by_msg_id(self):
        msg, dup = self.store.append_message(
            "muse-phu", "hoi", None, None, "Cho hoi chut", "m-aaaaaaaaaaaa")
        self.assertFalse(dup)
        self.assertEqual(msg["seq"], 1)
        again, dup = self.store.append_message(
            "muse-phu", "hoi", None, None, "Cho hoi chut", "m-aaaaaaaaaaaa")
        self.assertTrue(dup)
        self.assertEqual(again["msg_id"], "m-aaaaaaaaaaaa")
        self.assertEqual(len(self.events()), 1)

    def test_giao_viec_rejected_via_messages(self):
        with self.assertRaises(store_mod.CenterError) as cm:
            self.store.append_message("muse-phu", "giao-viec", "muse-chinh",
                                      None, "Tu giao", "m-aaaaaaaaaaab")
        self.assertEqual(cm.exception.error, "kind_not_allowed")

    def test_bao_cao_first_is_completion_rest_are_progress(self):
        # V3-GC-01: tin bao-cao thu 2 tro di sau da-bao-xong chi la
        # bao tien do bo sung, khong doi trang thai.
        task, _ = _make_task(self.store)
        task_id = task["task_id"]
        # Bao-cao truoc khi bao xong: chi la tien do.
        early, _ = self.store.append_message(
            "muse-phu", "bao-cao", None, task_id, "Dang lam duoc nua",
            "m-aaaaaaaaaa01")
        self.assertEqual(early["report_role"], "progress")
        self.move_to_reported(task_id)
        first, _ = self.store.append_message(
            "muse-phu", "bao-cao", None, task_id, "Xong roi",
            "m-aaaaaaaaaa02")
        self.assertEqual(first["report_role"], "completion")
        second, _ = self.store.append_message(
            "muse-phu", "bao-cao", None, task_id, "Bo sung them chi tiet",
            "m-aaaaaaaaaa03")
        self.assertEqual(second["report_role"], "progress")
        self.assertEqual(self.store.get_task(task_id)["status"],
                         "da-bao-xong")
        self.assertEqual(
            self.store.classify_bao_cao(task_id, first["seq"],
                                        "muse-phu"),
            "completion")
        self.assertEqual(
            self.store.classify_bao_cao(task_id, second["seq"],
                                        "muse-phu"),
            "progress")

    def test_bad_msg_id_rejected(self):
        with self.assertRaises(store_mod.CenterError) as cm:
            self.store.append_message("muse-phu", "hoi", None, None,
                                      "Xin chao", "khong-dung-mau")
        self.assertEqual(cm.exception.error, "bad_msg_id")


class TestSeenAt(StoreFixture):
    def test_record_seen_first_only_and_only_assignee(self):
        task, _ = _make_task(self.store)
        task_id = task["task_id"]
        newly = self.store.record_seen("muse-chinh", [task_id])
        self.assertEqual(newly, [])  # chinh khong phai nguoi nhan
        newly = self.store.record_seen("muse-phu", [task_id])
        self.assertEqual(newly, [task_id])
        seen_at = self.store.get_task(task_id)["seen_at"]
        self.assertIsNotNone(seen_at)
        newly = self.store.record_seen("muse-phu", [task_id])
        self.assertEqual(newly, [])
        self.assertEqual(self.store.get_task(task_id)["seen_at"], seen_at)


class TestReassignAndRebuild(StoreFixture):
    def test_reassign_resets_seen(self):
        task, _ = _make_task(self.store)
        task_id = task["task_id"]
        self.store.record_seen("muse-phu", [task_id])
        self.assertIsNotNone(self.store.get_task(task_id)["seen_at"])
        task = self.store.reassign_task(task_id, "muse-chinh",
                                        "owner")
        self.assertEqual(task["status"], "moi")
        self.assertIsNone(task["seen_at"])
        self.assertEqual(task["assigned_to"], ["muse-chinh"])
        seen = json.loads((self.root / "data" / "center"
                           / "seen_state.json").read_text(
                               encoding="utf-8"))
        self.assertNotIn(task_id, seen.get("seen", {}).get("muse-phu", {}))

    def test_rebuild_restores_snapshot_and_repairs_orphan(self):
        task, _ = _make_task(self.store)
        task_id = task["task_id"]
        self.store.record_seen("muse-phu", [task_id])
        # Xoa snapshot + xoa dong tin giao-viec khoi log.
        (self.root / "data" / "center" / "tasks_state.json").unlink()
        events = self.events()
        kept = [row for row in events
                if not (row.get("kind") == "message"
                        and (row.get("record") or {}).get("kind")
                        == "giao-viec")]
        (self.root / "data" / "center" / "events.jsonl").write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n"
                    for row in kept), encoding="utf-8")
        stats = self.store.rebuild_tasks_state()
        self.assertEqual(stats["tasks"], 1)
        self.assertEqual(stats["orphan_repaired"], 1)
        rebuilt = self.store.get_task(task_id)
        self.assertEqual(rebuilt["status"], "moi")
        self.assertIsNotNone(rebuilt["seen_at"])

    def test_rebuild_drops_seen_before_handover(self):
        task, _ = _make_task(self.store)
        task_id = task["task_id"]
        self.store.record_seen("muse-phu", [task_id])
        old_seen = self.store.get_task(task_id)["seen_at"]
        self.assertIsNotNone(old_seen)
        self.store.reassign_task(task_id, "muse-chinh", "owner")
        # Gia lap muc seen cu sot lai trong file (chua duoc xoa):
        # chen lai moc cu (truoc lan chuyen tay) vao seen_state.
        seen_path = self.root / "data" / "center" / "seen_state.json"
        seen_path.write_text(json.dumps(
            {"version": 1,
             "seen": {"muse-phu": {task_id: old_seen}}}),
            encoding="utf-8")
        stats = self.store.rebuild_tasks_state()
        self.assertEqual(stats["seen_dropped"], 1)
        rebuilt = self.store.get_task(task_id)
        self.assertIsNone(rebuilt["seen_at"])


class TestPrune(StoreFixture):
    def test_prune_archives_old_events_and_keeps_tasks(self):
        task, _ = _make_task(self.store, due=DUE_PAST)
        task_id = task["task_id"]
        self.move_to_reported(task_id)
        self.store.change_status(task_id, "da-xac-nhan", "muse-chinh",
                                 "assigned_from", None, "fin-1")
        # Gia tuoi toan bo log: doi "at" ve 40 ngay truoc.
        old = (datetime.now(timezone.utc)
               - timedelta(days=40)).isoformat()
        events = self.events()
        for row in events:
            row["at"] = old
        (self.root / "data" / "center" / "events.jsonl").write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n"
                    for row in events), encoding="utf-8")
        # Gia tuoi ca snapshot (updated_at ve 40 ngay truoc) de viec
        # xong du dieu kien archive.
        snap_path = self.root / "data" / "center" / "tasks_state.json"
        snap = json.loads(snap_path.read_text(encoding="utf-8"))
        snap["tasks"][task_id]["updated_at"] = old
        snap_path.write_text(json.dumps(snap, ensure_ascii=False),
                             encoding="utf-8")
        stats = self.store.prune()
        self.assertEqual(stats["cut"], len(events))
        self.assertEqual(stats["kept"], 0)
        archive = self.root / "data" / "center" / "archive" / (
            stats["archive_file"])
        self.assertTrue(archive.exists())
        archived = archive.read_text(encoding="utf-8")
        self.assertIn(task_id, archived)
        # Snapshot song van giu viec (tra GET duoc).
        self.assertEqual(self.store.get_task(task_id)["status"],
                         "da-xac-nhan")
        self.assertEqual(stats["archived_tasks"], 1)

    def test_prune_without_watermark_never_cuts_fresh_by_count(self):
        for i in range(3):
            _make_task(self.store, client_key="ck-p%d" % i,
                       title="Viec %d" % i)
        stats = self.store.prune(max_events=2)
        self.assertEqual(stats["cut"], 0)
        self.assertEqual(stats["kept"], len(self.events()))


class TestR6Patterns(unittest.TestCase):
    def test_five_classes_blocked(self):
        cases = [
            ("center_secret",
             "center fetch secret = TEST-FAKE-CENTER-FETCH-0001"),
            ("queue_secret",
             "queue secret: TEST-FAKE-QUEUE-0001"),
            ("sync_secret",
             "sync secret = TEST-FAKE-SYNC-0001"),
            ("bot_token",
             "bot token = TEST-FAKE-BOT-TOKEN-0001"),
            ("bot_token", "123456:TEST-FAKE-TELEGRAM-TOKEN-ABCDEF1234"),
            ("ui_password",
             "mat khau UI = TEST-FAKE-UI-PASS-0001"),
        ]
        for expected, text in cases:
            self.assertEqual(store_mod.find_secret_like(text), expected,
                             text)

    def test_clean_text_passes(self):
        for text in ("Lam xong bao cao tuan", "Hen gap luc 10 gio",
                     "token cua tro choi nay la gi?", "mat khau wifi?"):
            self.assertIsNone(store_mod.find_secret_like(text), text)


class TestAccountsAndConfig(unittest.TestCase):
    def test_read_accounts_flag_defaults_false(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _accounts(root, participating=("muse-chinh",))
            accounts = store_mod.read_accounts(root)
            self.assertTrue(accounts["muse-chinh"]["center_participating"])
            self.assertFalse(accounts["muse-phu"]["center_participating"])
            self.assertFalse(accounts["muse-ngoai"]["center_participating"])
            self.assertEqual(store_mod.read_accounts(Path(tmp) / "khong-co"),
                             {})

    def test_center_config_default_and_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(
                store_mod.load_center_config(root)["overdue_severe_hours"],
                24)
            (root / "ui-config").mkdir()
            (root / "ui-config" / "center.json").write_text(
                json.dumps({"overdue_severe_hours": 48}), encoding="utf-8")
            self.assertEqual(
                store_mod.load_center_config(root)["overdue_severe_hours"],
                48)

    def test_center_secrets_read_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertIsNone(
                store_mod.read_center_secret(root, "muse-chinh", "fetch"))
            self.assertFalse(store_mod.has_center_secrets(root,
                                                           "muse-chinh"))
            _secrets(root, "muse-chinh")
            self.assertEqual(
                store_mod.read_center_secret(root, "muse-chinh", "fetch"),
                b"TEST-FAKE-CENTER-FETCH-MUSE-CHINH")
            self.assertTrue(store_mod.has_center_secrets(root,
                                                          "muse-chinh"))


if __name__ == "__main__":
    unittest.main()
