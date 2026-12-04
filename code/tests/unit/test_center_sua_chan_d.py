#!/usr/bin/env python3
"""Test sua K23-B2b (D17): ap phuong an (A) cho lane viec — doi xung
cach sua chat (D15).

Hook giai phong claim viec cua cac plan viec KHONG DUOC WAKE trong
chu ky (qua CLI ``center_claims.py release-task``, doi chieu holder).
Bao phu: plan viec mang holder; kich ban K23-B2b (chat + viec cung
cho — truoc sua viec cho ~900 giay, sau sua viec lap lai ngay chu ky
sau); plan viec duoc wake giu claim; kich ban an toan (claim worker
khong bi go); CLI release-task (khop/lech/khong co claim/task sai
mau/go 2 lan). unittest, stdlib-only, root tam, khong secret that.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "muse-side"))
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT.parent / "multibot-runtime" / "ops"))

_IMPORT_ERROR = None
try:
    import center_claims  # noqa: E402
    import center_dispatcher  # noqa: E402
    import center_plan_cycle  # noqa: E402
except ImportError as _exc:  # cay dich thieu module muse-side/ops
    _IMPORT_ERROR = _exc


def setUpModule():
    if _IMPORT_ERROR is not None:
        raise unittest.SkipTest(
            "pham vi cay dich khong co module muse-side/ops: %s"
            % _IMPORT_ERROR)


ME = "muse-chinh"
TASK_ID = "t-abcdef000001"
NOW = time.time()


def _iso(epoch):
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()


def _append_jsonl(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(obj, ensure_ascii=False) + "\n")


def _write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def _msg_record(sender="owner", room="chung", to_account=None,
                msg_id="m-000000000001", created_at=None):
    return {
        "schema_version": 1, "msg_id": msg_id,
        "from_account": sender, "to_account": to_account,
        "kind": "hoi", "task_id": None, "body": "Tin thu",
        "created_at": created_at or _iso(NOW),
        "report_role": None, "room": room, "mentions": None,
    }


def _task_record(task_id=TASK_ID, assigned_to=None, status="mo"):
    return {
        "task_id": task_id, "title": "Viec thu",
        "status": status, "assigned_to": assigned_to or [ME],
        "created_at": _iso(NOW),
    }


def _muse_root(tmp, messages=(), tasks=(), config_accounts=()):
    root = Path(tmp)
    root.mkdir(parents=True, exist_ok=True)
    for seq, record in messages:
        _append_jsonl(root / "center_messages.jsonl", {
            "seq": seq, "at": record.get("created_at"),
            "msg_id": record.get("msg_id"), "record": record})
    for task_id, record in tasks:
        _write_json(root / "center_tasks" / ("%s.json" % task_id), {
            "task_id": task_id, "seq": 1, "record": record})
    for account_id in config_accounts:
        _write_json(root / "center-config" / ("%s.json" % account_id),
                    {})
    return root


def _cli_release_task(root, account_id, task_id, holder):
    """Goi CLI that nhu hook goi; tra ve (exit_code, stdout, stderr)."""
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "muse-side" / "center_claims.py"),
         "release-task", "--root", str(root),
         "--account-id", account_id, "--task-id", task_id,
         "--holder", holder],
        capture_output=True, text=True)
    return proc.returncode, proc.stdout, proc.stderr


def _cli_release_room(root, account_id, room, holder):
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "muse-side" / "center_claims.py"),
         "release-room", "--root", str(root),
         "--account-id", account_id, "--room", room,
         "--holder", holder],
        capture_output=True, text=True)
    return proc.returncode, proc.stdout, proc.stderr


def _hook_release_tasks(root, tasks, woken=None):
    """Mo phong dung buoc release viec cua hook (D17-A): go claim
    cua moi muc center_tasks TRU muc vua wake (khop account_id +
    task_id). ``woken`` = (account_id, task_id) hoac None (wake lane
    bot/chat/silent — go het)."""
    for task in tasks:
        if woken is not None \
                and (task["account_id"], task["task_id"]) == woken:
            continue
        code, _out, _err = _cli_release_task(
            root, task["account_id"], task["task_id"], task["holder"])
        assert code == 0, "CLI release-task exit %d" % code


def _hook_release_chats(root, chats, woken=None):
    """Mo phong dung buoc release chat cua hook (D15-A)."""
    for chat in chats:
        if woken is not None \
                and (chat["account_id"], chat["room"]) == woken:
            continue
        code, _out, _err = _cli_release_room(
            root, chat["account_id"], chat["room"], chat["holder"])
        assert code == 0, "CLI release-room exit %d" % code


def _mark_chat_replied(root, room, seq):
    """Mo phong worker chat tra loi xong: ghi moc da tra loi + go
    claim phong (tuong duong ket qua cua center_chat_brief
    --mark-replied sau khi cau tra loi vao outbox)."""
    _write_json(
        Path(root) / "center_chat_state" / ("%s.json" % ME),
        {"rooms": {room: {"replied_up_to_seq": seq}},
         "discussion_rounds": {}})
    center_claims.release_room(root, ME, room)


class PlanCarriesHolderTest(unittest.TestCase):
    """Plan viec mang holder khop file claim (co so cho hook doi
    chieu khi release) — doi xung plan chat (D15)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="center-sua-d-")
        self.addCleanup(self.tmp.cleanup)

    def test_run_planning_tasks_carry_holder(self):
        root = _muse_root(
            Path(self.tmp.name) / "muse",
            tasks=[(TASK_ID, _task_record())],
            config_accounts=[ME])
        plan, chats, _stuck, _summary = center_plan_cycle.run_planning(
            root)
        self.assertEqual(chats, [])
        self.assertEqual(len(plan), 1)
        self.assertEqual(plan[0]["task_id"], TASK_ID)
        self.assertTrue(
            str(plan[0]["holder"]).startswith("center_dispatcher:"),
            plan[0])
        claim = center_claims.holder_of(root, ME, TASK_ID)
        self.assertIsNotNone(claim)
        self.assertEqual(claim.get("holder"), plan[0]["holder"])

    def test_summary_carries_woken_holder(self):
        """Dispatcher tra holder claim viec vua giu trong summary
        chu ky (duong chinh de planner mang holder vao plan)."""
        root = _muse_root(
            Path(self.tmp.name) / "muse",
            tasks=[(TASK_ID, _task_record())])

        def _worker_fn(account_id, task, ctx):
            return {}

        summary = center_dispatcher.run_cycle_for_account(
            root, ME, deps={"worker_fn": _worker_fn,
                            "log_fn": lambda msg: None})
        self.assertEqual(summary["woken"], 1)
        self.assertEqual(summary["woken_task_id"], TASK_ID)
        self.assertTrue(
            str(summary["woken_holder"]).startswith(
                "center_dispatcher:"), summary)
        claim = center_claims.holder_of(root, ME, TASK_ID)
        self.assertEqual(claim.get("holder"), summary["woken_holder"])


class ScenarioK23B2bTest(unittest.TestCase):
    """K23-B2b: viec + chat cung cho — hook wake chat thi viec phai
    duoc lap lai ngay chu ky sau (khong cho ~900 giay nhu truoc)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="center-sua-d-")
        self.addCleanup(self.tmp.cleanup)

    def _root_with_chat_and_task(self, name):
        return _muse_root(
            Path(self.tmp.name) / name,
            messages=[(1, _msg_record(room="dm:%s" % ME))],
            tasks=[(TASK_ID, _task_record())],
            config_accounts=[ME])

    def test_before_fix_task_blocked_until_lease_expires(self):
        """TRUOC sua (khong co buoc release viec): chu ky 2 cho
        center_tasks=[]; chi sau khi tua mtime claim 901 giay (het
        lease 900s) viec moi lap lai — do la ~900 giay cho."""
        root = self._root_with_chat_and_task("muse-before")
        plan1, chats1, _s, _sm = center_plan_cycle.run_planning(root)
        self.assertEqual(len(chats1), 1)
        self.assertEqual(len(plan1), 1)
        self.assertTrue(center_claims.is_claimed(root, ME, TASK_ID))
        # (Sua 28/11) Chu ky 2 khong co buoc release: viec re-wake
        # cung wake_id ngay (khong cho lease nua).
        plan2, _chats2, _s, _sm = center_plan_cycle.run_planning(root)
        self.assertEqual(len(plan2), 1)
        self.assertEqual(plan2[0]["wake_id"], plan1[0]["wake_id"])
        # Tua nhanh 901 giay -> het lease -> viec lap lai, wake duoc.
        claim_path = center_claims.claim_path(root, ME, TASK_ID)
        now = time.time()
        os.utime(claim_path, (now - 901, now - 901))
        self.assertTrue(center_claims.is_expired(root, ME, TASK_ID,
                                                 now=now))
        plan3, _chats3, _s, _sm = center_plan_cycle.run_planning(root)
        self.assertEqual(len(plan3), 1)
        self.assertEqual(plan3[0]["task_id"], TASK_ID)

    def test_after_fix_task_replanned_next_cycle(self):
        """SAU sua (hook go claim viec cua plan khong duoc wake):
        chu ky 2 lap lai viec ngay — khong cho 900 giay."""
        root = self._root_with_chat_and_task("muse-after")
        t0 = time.time()
        plan1, chats1, _s, _sm = center_plan_cycle.run_planning(root)
        self.assertEqual(len(chats1), 1)
        self.assertEqual(len(plan1), 1)
        self.assertEqual(chats1[0]["seqs"], [1])
        self.assertEqual(plan1[0]["task_id"], TASK_ID)
        # Mo phong hook chu ky 1 wake CHAT: go claim chat tru muc
        # vua wake (khong co — chat duoc wake giu claim) + go het
        # claim viec (viec khong duoc wake).
        _hook_release_chats(root, chats1,
                            woken=(ME, "dm:%s" % ME))
        _hook_release_tasks(root, plan1, woken=None)
        self.assertTrue(center_claims.is_room_claimed(
            root, ME, "dm:%s" % ME))
        self.assertFalse(center_claims.is_claimed(root, ME, TASK_ID))
        # Mo phong worker chat tra loi xong seq 1.
        _mark_chat_replied(root, "dm:%s" % ME, 1)
        # Chu ky 2 (ngay sau, cach chu ky 1 vai phan tram giay):
        # viec lap lai ngay, khong cho het lease 900 giay.
        plan2, chats2, _s, _sm = center_plan_cycle.run_planning(root)
        gap = time.time() - t0
        self.assertEqual(chats2, [])
        self.assertEqual(len(plan2), 1)
        self.assertEqual(plan2[0]["task_id"], TASK_ID)
        self.assertLess(gap, 900,
                        "viec lap lai sau %.1fs — phai << 900s" % gap)


class WokenTaskKeepsClaimTest(unittest.TestCase):
    """Plan viec duoc wake giu nguyen claim — chu ky sau khong lap
    lai viec do (worker dang lam), doi xung plan chat duoc wake."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="center-sua-d-")
        self.addCleanup(self.tmp.cleanup)

    def test_woken_task_not_replanned_next_cycle(self):
        root = _muse_root(
            Path(self.tmp.name) / "muse",
            tasks=[(TASK_ID, _task_record())],
            config_accounts=[ME])
        plan1, _chats, _s, _sm = center_plan_cycle.run_planning(root)
        self.assertEqual(len(plan1), 1)
        # Mo phong hook wake VIEC: chi go cac muc viec tru muc vua
        # wake — muc duy nhat nay duoc giu lai.
        _hook_release_tasks(root, plan1, woken=(ME, TASK_ID))
        self.assertTrue(center_claims.is_claimed(root, ME, TASK_ID))
        # (Sua 28/11) Worker chua ack: chu ky 2 re-wake cung wake_id.
        plan2, _chats, _s, _sm = center_plan_cycle.run_planning(root)
        self.assertEqual(len(plan2), 1)
        self.assertEqual(plan2[0]["wake_id"], plan1[0]["wake_id"])


class WorkerClaimSafetyTest(unittest.TestCase):
    """An toan: claim do worker giu (holder khac
    ``center_dispatcher:*``) KHONG bi go khi chay buoc release
    cua hook — du holder truyen vao co trung hay khong."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="center-sua-d-")
        self.addCleanup(self.tmp.cleanup)
        self.now = time.time()

    def test_worker_claim_survives_hook_release(self):
        root = _muse_root(Path(self.tmp.name) / "muse")
        self.assertTrue(center_claims.claim(
            root, ME, TASK_ID, "worker:task-123", now=self.now))
        # Holder lech (plan cu) -> khong go, exit 0.
        code, _out, err = _cli_release_task(
            root, ME, TASK_ID, "center_dispatcher:%d" % int(self.now))
        self.assertEqual(code, 0)
        self.assertIn("holder lech", err)
        self.assertTrue(center_claims.is_claimed(
            root, ME, TASK_ID, now=self.now))
        # Ke ca goi dung holder worker -> tien to chan, khong go.
        code, _out, err = _cli_release_task(
            root, ME, TASK_ID, "worker:task-123")
        self.assertEqual(code, 0)
        self.assertIn("khong phai cua dispatcher", err)
        self.assertTrue(center_claims.is_claimed(
            root, ME, TASK_ID, now=self.now))
        holder = center_claims.holder_of(root, ME, TASK_ID)
        self.assertEqual(holder.get("holder"), "worker:task-123")


class CliReleaseTaskTest(unittest.TestCase):
    """CLI release-task: khop -> go; lech -> khong go; khong co
    claim -> exit 0; task sai mau -> exit 0. Khong truong hop nao
    lam hong chu ky hook (exit luon 0 tru khi thieu tham so)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="center-sua-d-")
        self.addCleanup(self.tmp.cleanup)
        self.now = time.time()

    def _seed_claim(self, root):
        holder = "center_dispatcher:%d" % int(self.now)
        self.assertTrue(center_claims.claim(
            root, ME, TASK_ID, holder, now=self.now))
        return holder

    def test_matching_holder_releases(self):
        root = _muse_root(Path(self.tmp.name) / "muse")
        holder = self._seed_claim(root)
        code, out, _err = _cli_release_task(root, ME, TASK_ID, holder)
        self.assertEqual(code, 0)
        self.assertIn("da go", out)
        self.assertFalse(center_claims.is_claimed(
            root, ME, TASK_ID, now=self.now))

    def test_mismatched_holder_keeps_claim(self):
        root = _muse_root(Path(self.tmp.name) / "muse")
        holder = self._seed_claim(root)
        code, _out, err = _cli_release_task(
            root, ME, TASK_ID, "center_dispatcher:9999999999")
        self.assertEqual(code, 0)
        self.assertIn("holder lech", err)
        self.assertTrue(center_claims.is_claimed(
            root, ME, TASK_ID, now=self.now))
        self.assertEqual(
            center_claims.holder_of(root, ME, TASK_ID).get("holder"),
            holder)

    def test_no_claim_exits_zero(self):
        root = _muse_root(Path(self.tmp.name) / "muse")
        code, _out, err = _cli_release_task(
            root, ME, TASK_ID, "center_dispatcher:1")
        self.assertEqual(code, 0)
        self.assertIn("khong co claim", err)

    def test_bad_task_id_exits_zero(self):
        root = _muse_root(Path(self.tmp.name) / "muse")
        holder = self._seed_claim(root)
        # Khoa claim phong chat khong bao gio la task hop le.
        code, _out, err = _cli_release_task(
            root, ME, "chat__chung", holder)
        self.assertEqual(code, 0)
        self.assertIn("sai mau", err)
        code, _out, err = _cli_release_task(
            root, ME, "khong-dung-mau", holder)
        self.assertEqual(code, 0)
        self.assertIn("sai mau", err)
        # Claim viec that van con nguyen sau 2 lan goi sai mau.
        self.assertTrue(center_claims.is_claimed(
            root, ME, TASK_ID, now=self.now))

    def test_release_is_idempotent(self):
        root = _muse_root(Path(self.tmp.name) / "muse")
        holder = self._seed_claim(root)
        self.assertEqual(
            _cli_release_task(root, ME, TASK_ID, holder)[0], 0)
        # Go lan 2: khong co claim nua, van exit 0.
        self.assertEqual(
            _cli_release_task(root, ME, TASK_ID, holder)[0], 0)


if __name__ == "__main__":
    unittest.main()
