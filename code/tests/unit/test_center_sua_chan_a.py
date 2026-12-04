#!/usr/bin/env python3
"""Test sua 2 [CHAN] audit v0.6.0 theo phuong an (A) — D15.

Hook giai phong claim phong cua cac plan chat KHONG DUOC WAKE trong
chu ky (qua CLI ``center_claims.py release-room``, doi chieu holder).
Bao phu: plan mang holder; kich ban 1 (lane bot chen ngang); kich
ban 2 (tin nhieu nguoi nhan); kich ban an toan (claim worker khong
bi go); CLI release (khop/lech/khong co claim/holder worker/phong
sai mau). unittest, stdlib-only, root tam, khong secret that.
"""

import json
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
PHU = "muse-phu"
BA = "muse-ba"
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


def _muse_root(tmp, messages=(), config_accounts=()):
    root = Path(tmp)
    root.mkdir(parents=True, exist_ok=True)
    for seq, record in messages:
        _append_jsonl(root / "center_messages.jsonl", {
            "seq": seq, "at": record.get("created_at"),
            "msg_id": record.get("msg_id"), "record": record})
    for account_id in config_accounts:
        _write_json(root / "center-config" / ("%s.json" % account_id),
                    {})
    return root


def _cli_release(root, account_id, room, holder):
    """Goi CLI that nhu hook goi; tra ve (exit_code, stdout, stderr)."""
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "muse-side" / "center_claims.py"),
         "release-room", "--root", str(root),
         "--account-id", account_id, "--room", room,
         "--holder", holder],
        capture_output=True, text=True)
    return proc.returncode, proc.stdout, proc.stderr


def _hook_release(root, chats, woken=None):
    """Mo phong dung buoc release cua hook (D15-A): go claim cua
    moi muc center_chats TRU muc vua wake (khop account_id + room).
    ``woken`` = (account_id, room) hoac None (wake lane bot/viec /
    silent — go het)."""
    for chat in chats:
        if woken is not None \
                and (chat["account_id"], chat["room"]) == woken:
            continue
        code, _out, _err = _cli_release(
            root, chat["account_id"], chat["room"], chat["holder"])
        assert code == 0, "CLI release exit %d" % code


class PlanCarriesHolderTest(unittest.TestCase):
    """Plan chat mang holder khop file claim (co so cho hook doi
    chieu khi release)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="center-sua-a-")
        self.addCleanup(self.tmp.cleanup)
        self.now = time.time()

    def test_plan_holder_matches_claim_file(self):
        root = _muse_root(Path(self.tmp.name) / "muse", messages=[
            (3, _msg_record(room="dm:%s" % ME)),
        ])
        plan = center_dispatcher.plan_chat_for_account(
            root, ME, deps={"log_fn": lambda msg: None}, now=self.now)
        self.assertIsNotNone(plan)
        self.assertEqual(plan["holder"],
                         "center_dispatcher:%d" % int(self.now))
        claim = center_claims.holder_of(
            root, ME, center_claims.chat_room_key("dm:%s" % ME))
        self.assertIsNotNone(claim)
        self.assertEqual(claim.get("holder"), plan["holder"])

    def test_run_planning_chats_carry_holder(self):
        root = _muse_root(Path(self.tmp.name) / "muse", messages=[
            (1, _msg_record(sender=ME, to_account=[PHU, BA])),
        ], config_accounts=[PHU, BA])
        _plan, chats, _stuck, _summary = center_plan_cycle.run_planning(
            root)
        self.assertEqual(len(chats), 2)
        for chat in chats:
            self.assertTrue(
                str(chat["holder"]).startswith("center_dispatcher:"),
                chat)
            claim = center_claims.holder_of(
                root, chat["account_id"],
                center_claims.chat_room_key(chat["room"]))
            self.assertEqual(claim.get("holder"), chat["holder"])


class Scenario1BotInterruptsTest(unittest.TestCase):
    """[CHAN]-1: lane bot chen ngang 1 chu ky thi chat khong ket
    15 phut nua — chu ky N+1 (+10s) lap lai ke hoach ngay sau khi
    hook go claim plan khong duoc wake."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="center-sua-a-")
        self.addCleanup(self.tmp.cleanup)
        self.now = time.time()

    def _plan(self, root, now):
        return center_dispatcher.plan_chat_for_account(
            root, ME, deps={"log_fn": lambda msg: None}, now=now)

    def test_blocked_before_release_replanned_after(self):
        root = _muse_root(Path(self.tmp.name) / "muse", messages=[
            (3, _msg_record(room="dm:%s" % ME)),
        ])
        plan_n = self._plan(root, self.now)
        self.assertIsNotNone(plan_n)
        self.assertTrue(center_claims.is_room_claimed(
            root, ME, "dm:%s" % ME, now=self.now))
        # (Sua 28/11) Truoc release: chu ky N+1 re-wake CUNG wake_id
        # (khong ket, khong sinh luot moi).
        _again = self._plan(root, self.now + 10)
        self.assertIsNotNone(_again)
        self.assertEqual(_again["wake_id"], plan_n["wake_id"])
        self.assertTrue(_again.get("rewake"))
        # Mo phong hook wake lane bot: go claim plan khong duoc wake.
        _hook_release(root, [plan_n], woken=None)
        self.assertFalse(center_claims.is_room_claimed(
            root, ME, "dm:%s" % ME, now=self.now + 10))
        # Sau release: chu ky N+1 (+10s) co plan lai, khong cho 900s.
        plan_next = self._plan(root, self.now + 10)
        self.assertIsNotNone(plan_next)
        self.assertEqual(plan_next["seqs"], [3])


class Scenario2MultiRecipientTest(unittest.TestCase):
    """[CHAN] C-01: tin 2 nguoi nhan — hook wake chats[0] + go claim
    cac plan con lai thi chu ky 2 lap lai plan cua nguoi thu 2 ngay
    (khong cho ~15 phut/nguoi)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="center-sua-a-")
        self.addCleanup(self.tmp.cleanup)

    def test_second_recipient_replanned_next_cycle(self):
        root = _muse_root(Path(self.tmp.name) / "muse", messages=[
            (1, _msg_record(sender=ME, to_account=[PHU, BA])),
        ], config_accounts=[PHU, BA])
        _plan, chats1, _stuck, _s = center_plan_cycle.run_planning(root)
        self.assertEqual(
            sorted(c["account_id"] for c in chats1), [BA, PHU])
        # (Sua 28/11) Truoc release: chu ky 2 re-wake cung wake_id
        # cho ca 2 phong (khong ket cho release).
        _plan, chats_blocked, _stuck, _s = center_plan_cycle.run_planning(
            root)
        self.assertEqual(len(chats_blocked), 2)
        self.assertTrue(all(c.get("rewake") for c in chats_blocked))
        # Can bang lai: claim van con (chu ky 2 khong lap duoc la do
        # claim, khong phai do het tin) — go claim theo buoc hook.
        # Dung ban sao rieng de chu ky 2 chay tren trang thai sach
        # cua chu ky 1 (khong bi anh huong boi chu ky 2 vua chay).
        root2 = _muse_root(Path(self.tmp.name) / "muse2", messages=[
            (1, _msg_record(sender=ME, to_account=[PHU, BA])),
        ], config_accounts=[PHU, BA])
        _plan, chats1, _stuck, _s = center_plan_cycle.run_planning(root2)
        self.assertEqual(len(chats1), 2)
        woken = (chats1[0]["account_id"], chats1[0]["room"])
        _hook_release(root2, chats1, woken=woken)
        # Plan duoc wake giu nguyen claim; plan con lai da duoc go.
        self.assertTrue(center_claims.is_room_claimed(
            root2, woken[0], woken[1]))
        other = [c for c in chats1
                 if (c["account_id"], c["room"]) != woken][0]
        self.assertFalse(center_claims.is_room_claimed(
            root2, other["account_id"], other["room"]))
        # (Sua 28/11) Chu ky 2: plan nguoi thu 2 xuat hien lai ngay,
        # kem re-wake cung wake_id cua plan da wake chua ack.
        _plan, chats2, _stuck, _s = center_plan_cycle.run_planning(root2)
        self.assertEqual(len(chats2), 2)
        _other2 = [c for c in chats2
                   if c["account_id"] == other["account_id"]]
        self.assertEqual(len(_other2), 1)
        self.assertEqual(_other2[0]["seqs"], [1])
        _rewake2 = [c for c in chats2 if c.get("rewake")]
        self.assertEqual(len(_rewake2), 1)
        self.assertEqual(_rewake2[0]["account_id"], woken[0])


class WorkerClaimSafetyTest(unittest.TestCase):
    """An toan: claim do worker giu (holder khac
    ``center_dispatcher:*``) KHONG bi go khi chay buoc release
    cua hook — du holder truyen vao co trung hay khong."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="center-sua-a-")
        self.addCleanup(self.tmp.cleanup)
        self.now = time.time()

    def test_worker_claim_survives_hook_release(self):
        root = _muse_root(Path(self.tmp.name) / "muse", messages=[
            (3, _msg_record(room="dm:%s" % ME)),
        ])
        room = "dm:%s" % ME
        self.assertTrue(center_claims.claim_room(
            root, ME, room, "worker:chat-123", now=self.now))
        # Holder lech (plan cu) -> khong go, exit 0.
        code, _out, err = _cli_release(
            root, ME, room, "center_dispatcher:%d" % int(self.now))
        self.assertEqual(code, 0)
        self.assertIn("holder lech", err)
        self.assertTrue(center_claims.is_room_claimed(
            root, ME, room, now=self.now))
        # Ke ca goi dung holder worker -> tien to chan, khong go.
        code, _out, err = _cli_release(
            root, ME, room, "worker:chat-123")
        self.assertEqual(code, 0)
        self.assertIn("khong phai cua dispatcher", err)
        self.assertTrue(center_claims.is_room_claimed(
            root, ME, room, now=self.now))
        holder = center_claims.holder_of(
            root, ME, center_claims.chat_room_key(room))
        self.assertEqual(holder.get("holder"), "worker:chat-123")


class CliReleaseTest(unittest.TestCase):
    """CLI release-room: khop -> go; lech -> khong go; khong co
    claim -> exit 0; phong sai mau -> exit 0. Khong truong hop nao
    lam hong chu ky hook (exit luon 0 tru khi thieu tham so)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="center-sua-a-")
        self.addCleanup(self.tmp.cleanup)
        self.now = time.time()

    def _seed_claim(self, root):
        holder = "center_dispatcher:%d" % int(self.now)
        self.assertTrue(center_claims.claim_room(
            root, ME, "chung", holder, now=self.now))
        return holder

    def test_matching_holder_releases(self):
        root = _muse_root(Path(self.tmp.name) / "muse")
        holder = self._seed_claim(root)
        code, out, _err = _cli_release(root, ME, "chung", holder)
        self.assertEqual(code, 0)
        self.assertIn("da go", out)
        self.assertFalse(center_claims.is_room_claimed(
            root, ME, "chung", now=self.now))

    def test_mismatched_holder_keeps_claim(self):
        root = _muse_root(Path(self.tmp.name) / "muse")
        holder = self._seed_claim(root)
        code, _out, err = _cli_release(
            root, ME, "chung", "center_dispatcher:9999999999")
        self.assertEqual(code, 0)
        self.assertIn("holder lech", err)
        self.assertTrue(center_claims.is_room_claimed(
            root, ME, "chung", now=self.now))
        self.assertEqual(
            center_claims.holder_of(
                root, ME, center_claims.chat_room_key("chung")
            ).get("holder"), holder)

    def test_no_claim_exits_zero(self):
        root = _muse_root(Path(self.tmp.name) / "muse")
        code, _out, err = _cli_release(
            root, ME, "chung", "center_dispatcher:1")
        self.assertEqual(code, 0)
        self.assertIn("khong co claim", err)

    def test_bad_room_exits_zero(self):
        root = _muse_root(Path(self.tmp.name) / "muse")
        code, _out, err = _cli_release(
            root, ME, "phong sai mau", "center_dispatcher:1")
        self.assertEqual(code, 0)
        self.assertIn("room phai la", err)

    def test_release_is_idempotent(self):
        root = _muse_root(Path(self.tmp.name) / "muse")
        holder = self._seed_claim(root)
        self.assertEqual(_cli_release(root, ME, "chung", holder)[0], 0)
        # Go lan 2: khong co claim nua, van exit 0.
        self.assertEqual(_cli_release(root, ME, "chung", holder)[0], 0)


if __name__ == "__main__":
    unittest.main()
