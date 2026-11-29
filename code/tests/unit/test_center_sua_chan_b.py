#!/usr/bin/env python3
"""Test sua sau audit vong lon v0.6.0 — thanh vien B (AUDIT-V060).

Bao phu (chi test moi, khong sua test hien co):
- NS-L1: khoa chung file center_chat_state/<account_id>.json
  (refresh_discussion_rounds + mark_chat_replied) + G-H4 (refresh
  chi ghi khoa discussion_rounds, giu nguyen rooms).
- NS-H1: W4 chi tinh mentions khi tin do chu nhan gui.
- G-L3: receiver chi kiem tra thao luan/tham gia voi kind == "hoi".
- G-L4: tin sau khi vong da dung van ghi vao kho.
- G-L5: doi chieu cheo UI (ui_store.center_discussion_rounds) vs
  phia Muse (center_discussion.compute_discussion_rounds).
- G-L6: center_chat_colors liet ke mau theo thu tu xuat hien.
- G-M1: "Gui lai tat ca" lap het cac trang thu chet (>200).
- G-H3: nhanh file loi trong brief (tra loi bang chu + noi ro ly do).
- G-H5: detect_stuck_chats loai phong dang co claim CU (worker
  dang tra loi); claim moi lap trong chu ky thi van bao tac (grace
  60 giay — giu hanh vi run_planning).

unittest, stdlib-only. Moi gia tri secret trong test deu la mau gia
dang ro rang ("TEST-FAKE-..."), khong secret that, khong noi dung
tin that.
"""

import ipaddress
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "muse-side"))
sys.path.insert(0, str(REPO_ROOT))

import center_chat_brief  # noqa: E402
import center_claims  # noqa: E402
import center_discussion  # noqa: E402
import center_dispatcher  # noqa: E402
import center_outbox  # noqa: E402
import center_state_lock  # noqa: E402
from pc.center import center_store  # noqa: E402
from pc.center.center_store import CenterStore  # noqa: E402
from pc.sync_receiver import receiver_main as receiver  # noqa: E402
from pc.ui import ui_store  # noqa: E402
from tests.unit.test_center_t3f import (  # noqa: E402
    SettingsUiFixture,
    _iso as _iso_t3f,
)

ME = "muse-chinh"
OTHER = "muse-phu"
THIRD = "muse-ba"
NOW = time.time()

SECRETS = {
    "muse-chinh": ("TEST-FAKE-CENTER-FETCH-CHINH",
                   "TEST-FAKE-CENTER-PUSH-CHINH"),
    "muse-phu": ("TEST-FAKE-CENTER-FETCH-PHU",
                 "TEST-FAKE-CENTER-PUSH-PHU"),
    "muse-ba": ("TEST-FAKE-CENTER-FETCH-BA",
                "TEST-FAKE-CENTER-PUSH-BA"),
    "muse-bon": ("TEST-FAKE-CENTER-FETCH-BON",
                 "TEST-FAKE-CENTER-PUSH-BON"),
    "muse-nam": ("TEST-FAKE-CENTER-FETCH-NAM",
                 "TEST-FAKE-CENTER-PUSH-NAM"),
    "muse-sau": ("TEST-FAKE-CENTER-FETCH-SAU",
                 "TEST-FAKE-CENTER-PUSH-SAU"),
    "muse-tat": ("TEST-FAKE-CENTER-FETCH-TAT",
                 "TEST-FAKE-CENTER-PUSH-TAT"),
    "muse-ngung": ("TEST-FAKE-CENTER-FETCH-NGUNG",
                   "TEST-FAKE-CENTER-PUSH-NGUNG"),
}
ACCOUNT_FLAGS = {
    "muse-chinh": (True, None),
    "muse-phu": (True, None),
    "muse-ba": (True, None),
    "muse-bon": (True, None),
    "muse-nam": (True, None),
    "muse-sau": (True, None),
    "muse-tat": (True, False),
    "muse-ngung": (False, None),
}
ACCOUNT_NAMES = {
    "muse-chinh": "Muse chinh",
    "muse-phu": "Muse phu",
    "muse-ba": "Muse ba",
    "muse-bon": "Muse bon",
    "muse-nam": "Muse nam",
    "muse-sau": "Muse sau",
    "muse-tat": "Muse tat thao luan",
    "muse-ngung": "Muse ngung",
}


def _iso(epoch):
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()


def _write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def _append_jsonl(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(obj, ensure_ascii=False) + "\n")


def _msg_record(kind="hoi", sender="owner", room="chung",
                to_account=None, mentions=None, msg_id="m-000000000001",
                created_at=None, source=None, task_id=None, file_meta=None,
                body="Tin thu"):
    record = {
        "schema_version": 1,
        "msg_id": msg_id,
        "from_account": sender,
        "to_account": to_account,
        "kind": kind,
        "task_id": task_id,
        "body": body,
        "created_at": created_at or _iso(NOW),
        "report_role": None,
        "room": room,
        "mentions": mentions,
    }
    if source is not None:
        record["source"] = source
    if file_meta is not None:
        record["file"] = file_meta
    return record


def _muse_root(tmp, messages=(), chat_state=None):
    """Thu muc goc Muse tam: center_messages.jsonl + (tuy chon)
    center_chat_state/<ME>.json."""
    root = Path(tmp)
    root.mkdir(parents=True, exist_ok=True)
    for seq, record in messages:
        _append_jsonl(root / "center_messages.jsonl", {
            "seq": seq, "at": record.get("created_at"),
            "msg_id": record.get("msg_id"), "record": record})
    if chat_state is not None:
        _write_json(root / "center_chat_state" / ("%s.json" % ME),
                    chat_state)
    return root


def _base_ctx(marker=0, source_ids=None, rounds=None,
              participating=True, discussion_enabled=True):
    return {
        "replied_up_to_seq": marker,
        "source_msg_ids": source_ids or set(),
        "discussion_rounds": rounds or {},
        "participating": participating,
        "discussion_enabled": discussion_enabled,
    }


def _discussion_messages():
    """2 luot thao luan chinh<->phu (vong mo, count 2)."""
    return [
        (1, _msg_record(sender=ME, to_account=[OTHER],
                        msg_id="m-000000000001")),
        (2, _msg_record(sender=OTHER, to_account=[ME],
                        msg_id="m-000000000002")),
    ]


# --- NS-L1 (+ G-H4) ----------------------------------------------------

class ChatStateLockTest(unittest.TestCase):
    """NS-L1: 2 duong ghi cung file trang thai khong lam mat du
    lieu cua nhau; G-H4: refresh chi ghi khoa discussion_rounds."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="center-sua-b-")
        self.addCleanup(self.tmp.cleanup)

    def _state_with_marker_and_rounds(self, marker=7):
        return {
            "account_id": ME,
            "rooms": {"chung": {"replied_up_to_seq": marker,
                                "updated_at": _iso(NOW)}},
            "discussion_rounds": {},
        }

    def test_refresh_preserves_replied_marker(self):
        # G-H4: refresh tinh lai vong (ghi khoa discussion_rounds)
        # nhung GIU NGUYEN khoa rooms (moc da tra loi).
        root = _muse_root(
            Path(self.tmp.name) / "muse", _discussion_messages(),
            self._state_with_marker_and_rounds())
        computed = center_discussion.refresh_discussion_rounds(root, ME)
        self.assertEqual(len(computed), 1)
        state = center_dispatcher.read_chat_state(root, ME)
        self.assertEqual(
            state["rooms"]["chung"]["replied_up_to_seq"], 7)
        self.assertEqual(state["discussion_rounds"], computed)

    def test_mark_preserves_discussion_rounds(self):
        root = _muse_root(Path(self.tmp.name) / "muse",
                          _discussion_messages())
        computed = center_discussion.refresh_discussion_rounds(root, ME)
        # (Sua 28/11) Ghi moc doi dedupe_key dung snapshot.
        center_outbox.enqueue_message(
            root, ME, "hoi", "Tra loi thu", task_id=None, room="chung",
            dedupe_key=center_chat_brief.chat_dedupe_key(
                ME, "chung", [2], part=1))
        marker = center_chat_brief.mark_chat_replied(
            root, ME, "chung", [2])
        self.assertEqual(marker, 2)
        state = center_dispatcher.read_chat_state(root, ME)
        self.assertEqual(state["discussion_rounds"], computed)
        self.assertEqual(
            state["rooms"]["chung"]["replied_up_to_seq"], 2)

    def test_mark_still_checks_outbox_before_writing(self):
        # Thu tu cu giu nguyen: chua co cau tra loi trong outbox thi
        # tu choi ghi moc, khong tao/sua file trang thai.
        root = _muse_root(
            Path(self.tmp.name) / "muse", _discussion_messages(),
            self._state_with_marker_and_rounds())
        before = (root / "center_chat_state"
                  / ("%s.json" % ME)).read_text(encoding="utf-8")
        with self.assertRaises(ValueError):
            center_chat_brief.mark_chat_replied(root, ME, "chung", [2])
        after = (root / "center_chat_state"
                 / ("%s.json" % ME)).read_text(encoding="utf-8")
        self.assertEqual(before, after)

    def test_interleaved_refresh_and_mark_do_not_lose_data(self):
        # 2 luong chay song song: 1 luong refresh (ghi vong), 1
        # luong mark (ghi moc); lap 25 vong, moi vong dat lai file
        # ve trang thai cu de mo lai cua so race. Cuoi moi vong ca
        # moc lan vong deu phai con nguyen.
        root = _muse_root(Path(self.tmp.name) / "muse",
                          _discussion_messages())
        # (Sua 28/11) Moi moc ghi can cau tra loi dung dedupe_key.
        for _m in range(101, 126):
            center_outbox.enqueue_message(
                root, ME, "hoi", "Tra loi thu", task_id=None,
                room="chung",
                dedupe_key=center_chat_brief.chat_dedupe_key(
                    ME, "chung", [_m], part=1))
        expected_rounds = center_discussion.compute_discussion_rounds(
            center_dispatcher.read_local_messages(root))
        state_path = root / "center_chat_state" / ("%s.json" % ME)
        # 1 luot ghi dau de tao lock file + thu muc trang thai.
        center_discussion.refresh_discussion_rounds(root, ME)
        self.assertTrue(
            (root / "center_chat_state"
             / ("%s.lock" % ME)).exists())
        for iteration in range(1, 26):
            marker = 100 + iteration
            _write_json(state_path, {
                "account_id": ME,
                "rooms": {"chung": {"replied_up_to_seq": marker - 1,
                                    "updated_at": _iso(NOW)}},
                "discussion_rounds": {},
            })
            barrier = threading.Barrier(2)
            errors = []

            def _refresh():
                try:
                    barrier.wait(timeout=10)
                    center_discussion.refresh_discussion_rounds(
                        root, ME)
                except Exception as exc:  # noqa: BLE001 - thu loi luong
                    errors.append(exc)

            def _mark():
                try:
                    barrier.wait(timeout=10)
                    center_chat_brief.mark_chat_replied(
                        root, ME, "chung", [marker])
                except Exception as exc:  # noqa: BLE001 - thu loi luong
                    errors.append(exc)

            first = threading.Thread(target=_refresh)
            second = threading.Thread(target=_mark)
            first.start()
            second.start()
            first.join(timeout=10)
            second.join(timeout=10)
            self.assertEqual(errors, [], "vong %d" % iteration)
            state = center_dispatcher.read_chat_state(root, ME)
            self.assertEqual(
                state["rooms"]["chung"]["replied_up_to_seq"], marker,
                "vong %d: mat moc" % iteration)
            self.assertEqual(
                state["discussion_rounds"], expected_rounds,
                "vong %d: mat vong" % iteration)


# --- NS-H1 ---------------------------------------------------------------

class ChatWakeMentionsOwnerOnlyTest(unittest.TestCase):
    """NS-H1: mentions chi tinh khi tin do chu nhan gui."""

    def test_muse_account_mention_does_not_wake_other(self):
        # A gui to_account=[B], body @muse-chinh: chi B du dieu kien
        # (qua to_account); muse-chinh KHONG wake them qua mentions.
        record = _msg_record(sender=OTHER, to_account=[THIRD],
                             mentions=[ME], room="chung")
        self.assertIn("W4", center_dispatcher.check_chat_wake(
            record, 5, ME, _base_ctx()))
        self.assertNotIn("W4", center_dispatcher.check_chat_wake(
            record, 5, THIRD, _base_ctx()))

    def test_owner_mention_still_wakes(self):
        # Chu nhan gui "Tat ca" + body @muse-chinh: muse-chinh van
        # wake duoc qua mentions (to_account=None).
        record = _msg_record(sender="owner", to_account=None,
                             mentions=[ME], room="chung")
        self.assertNotIn("W4", center_dispatcher.check_chat_wake(
            record, 5, ME, _base_ctx()))
        record_phu = _msg_record(sender="owner", to_account=None,
                                 mentions=[OTHER], room="chung")
        self.assertNotIn("W4", center_dispatcher.check_chat_wake(
            record_phu, 5, OTHER, _base_ctx()))
        self.assertIn("W4", center_dispatcher.check_chat_wake(
            record_phu, 5, ME, _base_ctx()))

    def test_owner_mention_ignored_when_to_account_set(self):
        # D16 (AUDIT-V060-LAN2): chu nhan ghi ro to_account=[muse-phu]
        # + body @muse-chinh → muse-chinh KHONG wake qua mentions;
        # chi muse-phu (nguoi trong to_account) duoc wake.
        record = _msg_record(sender="owner", to_account=[OTHER],
                             mentions=[ME], room="chung",
                             body="@muse-chinh xem giup")
        self.assertIn("W4", center_dispatcher.check_chat_wake(
            record, 5, ME, _base_ctx()))
        self.assertNotIn("W4", center_dispatcher.check_chat_wake(
            record, 5, OTHER, _base_ctx()))

    def test_muse_account_to_account_still_wakes(self):
        record = _msg_record(sender=OTHER, to_account=[ME],
                             mentions=[THIRD], room="chung")
        self.assertNotIn("W4", center_dispatcher.check_chat_wake(
            record, 5, ME, _base_ctx()))

    def test_plan_only_for_to_account_recipient(self):
        # Cung 1 tin: muse-ba co plan, muse-chinh khong co plan.
        messages = [(
            5, _msg_record(sender=OTHER, to_account=[THIRD],
                           mentions=[ME], room="chung",
                           body="@muse-chinh xem giup",
                           msg_id="m-000000000005"))]
        deps = {"log_fn": lambda msg: None}
        root_ba = _muse_root(Path(self.tmp.name) / "muse-ba", messages)
        plan_ba = center_dispatcher.plan_chat_for_account(
            root_ba, THIRD, deps=deps, now=NOW)
        self.assertIsNotNone(plan_ba)
        self.assertEqual(plan_ba["room"], "chung")
        self.assertEqual(plan_ba["seqs"], [5])
        root_chinh = _muse_root(Path(self.tmp.name) / "muse-chinh",
                                messages)
        plan_chinh = center_dispatcher.plan_chat_for_account(
            root_chinh, ME, deps=deps, now=NOW)
        self.assertIsNone(plan_chinh)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="center-sua-b-")
        self.addCleanup(self.tmp.cleanup)


# --- Receiver: G-L3 + G-L4 ----------------------------------------------

def _write_accounts_pc(root):
    accounts = {}
    for account_id, (participating, discussion) in ACCOUNT_FLAGS.items():
        record = {"display_name": ACCOUNT_NAMES[account_id],
                  "center_participating": participating}
        if discussion is not None:
            record["center_discussion_enabled"] = discussion
        accounts[account_id] = record
    _write_json(root / "ui-config" / "accounts.json",
                {"version": 1, "accounts": accounts})


def _serve(make_server_fn):
    server = make_server_fn()
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever,
                              kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    return server, port, thread


def _stop(server, thread):
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def _http(port, method, path, payload=None, secret=None):
    url = "http://127.0.0.1:%d%s" % (port, path)
    body = json.dumps(payload).encode("utf-8") if payload is not None \
        else None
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


class ReceiverFixture(unittest.TestCase):
    """Fixture receiver that (khong gateway)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="center-sua-b-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "secrets").mkdir(parents=True)
        (self.root / "ui-config").mkdir(parents=True)
        (self.root / "data" / "bot-a").mkdir(parents=True)
        (self.root / "registry.json").write_text(json.dumps({
            "version": 1,
            "bots": {"bot-a": {"bot_id": "bot-a",
                               "platform": "zalo"}}}))
        (self.root / "secrets" / "bot-a.sync_secret").write_text(
            "TEST-FAKE-SYNC-BOT-A\n")
        _write_accounts_pc(self.root)
        for account, (fetch, push) in SECRETS.items():
            (self.root / "secrets"
             / ("center-%s.fetch_secret" % account)).write_text(
                fetch + "\n")
            (self.root / "secrets"
             / ("center-%s.push_secret" % account)).write_text(
                push + "\n")
        self.networks = [ipaddress.ip_network("127.0.0.0/8"),
                         ipaddress.ip_network("::1/128")]
        self.rc_ctx = receiver.ReceiverContext(
            self.root, self.networks, log_fn=lambda msg: None, min_gap=0)
        self.rc_server, self.rc_port, self.rc_thread = _serve(
            lambda: receiver.make_server(self.rc_ctx, "127.0.0.1", 0))
        self.addCleanup(_stop, self.rc_server, self.rc_thread)
        self.store = CenterStore(self.root)
        self._msg_n = 0

    def _msg_id(self):
        self._msg_n += 1
        return "m-%012x" % self._msg_n

    def _push(self, account, to_account, kind="hoi", body="Tin thu"):
        return _http(self.rc_port, "POST",
                     "/v1/center/%s/messages" % account, payload={
                         "msg_id": self._msg_id(), "kind": kind,
                         "to_account": to_account, "task_id": None,
                         "body": body, "room": "chung"},
                     secret=SECRETS[account][1])

    def _event_count(self):
        return len(self.store.read_events())


class ReceiverDiscussionCheckScopeTest(ReceiverFixture):
    """G-L3: chi kind == "hoi" moi bi kiem tra thao luan/tham gia."""

    def test_bao_cao_with_to_account_not_blocked(self):
        # Nguoi gui tat thao luan + dich tam ngung + dich tat thao
        # luan: bao-cao kem to_account deu KHONG bi 403 oan.
        status, body = self._push("muse-tat", ["muse-phu"],
                                  kind="bao-cao", body="Bao cao tuan")
        self.assertEqual(status, 200, body)
        status, body = self._push(ME, ["muse-ngung"],
                                  kind="bao-cao", body="Bao cao tuan")
        self.assertEqual(status, 200, body)
        status, body = self._push(ME, ["muse-tat"],
                                  kind="bao-cao", body="Bao cao tuan")
        self.assertEqual(status, 200, body)
        self.assertEqual(self._event_count(), 3)

    def test_hoi_discussion_checks_still_block(self):
        # Cung cac truong hop tren nhung kind=hoi thi van 403 dung.
        status, body = self._push("muse-tat", ["muse-phu"],
                                  kind="hoi", body="Hoi thao luan")
        self.assertEqual(status, 403)
        self.assertEqual(body.get("error"), "discussion_disabled")
        status, body = self._push(ME, ["muse-ngung"],
                                  kind="hoi", body="Hoi thao luan")
        self.assertEqual(status, 403)
        self.assertEqual(body.get("error"),
                         "to_account_not_participating")
        status, body = self._push(ME, ["muse-tat"],
                                  kind="hoi", body="Hoi thao luan")
        self.assertEqual(status, 403)
        self.assertEqual(body.get("error"), "discussion_disabled")
        self.assertEqual(self._event_count(), 0)


class ReceiverMessageAfterRoundStoppedTest(ReceiverFixture):
    """G-L4: tin sau khi vong da dung van ghi vao kho."""

    def test_sixth_message_still_stored(self):
        turns = [(ME, [OTHER]), (OTHER, [ME]), (ME, [OTHER]),
                 (OTHER, [ME]), (ME, [OTHER])]
        for sender, targets in turns:
            status, body = self._push(sender, targets,
                                      kind="hoi", body="Luot thao luan")
            self.assertEqual(status, 200, body)
        self.assertEqual(self._event_count(), 5)
        # Luot thu 6 (vong da dung 5 luot): receiver khong kiem tra
        # vong — tin van ghi vao kho, chu nhan van thay.
        status, body = self._push(OTHER, [ME], kind="hoi",
                                  body="Luot thu 6 sau khi dung")
        self.assertEqual(status, 200, body)
        self.assertEqual(self._event_count(), 6)
        last = self.store.read_events()[-1]["record"]
        self.assertEqual(last["body"], "Luot thu 6 sau khi dung")


# --- G-L5: doi chieu cheo UI vs phia Muse -------------------------------

def _normalize_ui_rounds(rounds):
    return sorted(
        (item["room"], item["opener"], tuple(item["participants"]),
         item["count"], item["state"], item["opened_seq"],
         item["last_seq"])
        for item in rounds)


def _normalize_muse_rounds(rounds):
    out = []
    for key, value in rounds.items():
        room, opener, participants = center_discussion.parse_discussion_key(
            key)
        out.append((room, opener, tuple(sorted(participants)),
                    value["count"], value["state"],
                    value["opened_seq"], value["last_seq"]))
    return sorted(out)


class DiscussionRoundsCrossCheckTest(unittest.TestCase):
    """G-L5: cung 1 chuoi tin mau -> UI va phia Muse cho cung ket
    qua dem/trang thai."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="center-sua-b-")
        self.addCleanup(self.tmp.cleanup)
        self.pc_root = Path(self.tmp.name) / "pc"
        self.pc_root.mkdir()
        _write_accounts_pc(self.pc_root)
        self.pc_store = CenterStore(self.pc_root)
        self.muse_root = Path(self.tmp.name) / "muse"
        self.muse_root.mkdir()
        self._seq = 0

    def _append_both(self, sender, targets, body="Tin thao luan"):
        self._seq += 1
        self.pc_store.append_message(
            sender, "hoi", list(targets), None, body,
            "m-%012d" % self._seq, room="chung")
        record = _msg_record(sender=sender, to_account=list(targets),
                             msg_id="m-%012d" % self._seq)
        _append_jsonl(self.muse_root / "center_messages.jsonl", {
            "seq": self._seq, "at": record.get("created_at"),
            "msg_id": record.get("msg_id"), "record": record})

    def _both_rounds(self):
        ui_rounds = _normalize_ui_rounds(
            ui_store.center_discussion_rounds(self.pc_root))
        muse_rounds = _normalize_muse_rounds(
            center_discussion.compute_discussion_rounds(
                center_dispatcher.read_local_messages(self.muse_root)))
        return ui_rounds, muse_rounds

    def test_five_turns_then_sixth_caps_at_five(self):
        for sender, targets in [(ME, [OTHER]), (OTHER, [ME]),
                                (ME, [OTHER]), (OTHER, [ME]),
                                (ME, [OTHER])]:
            self._append_both(sender, targets)
        ui_rounds, muse_rounds = self._both_rounds()
        self.assertEqual(ui_rounds, muse_rounds)
        self.assertEqual(len(ui_rounds), 1)
        self.assertEqual(ui_rounds[0][3], 5)  # count
        self.assertEqual(ui_rounds[0][4], "dong")
        # Luot thu 6 sau khi dung: count GIU 5, chi last_seq tang.
        self._append_both(OTHER, [ME])
        ui_rounds, muse_rounds = self._both_rounds()
        self.assertEqual(ui_rounds, muse_rounds)
        self.assertEqual(ui_rounds[0][3], 5)
        self.assertEqual(ui_rounds[0][4], "dong")
        self.assertEqual(ui_rounds[0][6], 6)  # last_seq

    def test_owner_message_resets_to_zero_and_keeps_round(self):
        for sender, targets in [(ME, [OTHER]), (OTHER, [ME]),
                                (ME, [OTHER]), (OTHER, [ME]),
                                (ME, [OTHER])]:
            self._append_both(sender, targets)
        self._append_both("owner", [OTHER], body="Chu nhan xen tin")
        ui_rounds, muse_rounds = self._both_rounds()
        self.assertEqual(ui_rounds, muse_rounds)
        # Vong GIU LAI (khong bi xoa): count 0, state mo.
        self.assertEqual(len(ui_rounds), 1)
        self.assertEqual(ui_rounds[0][3], 0)
        self.assertEqual(ui_rounds[0][4], "mo")
        # Tin thao luan tiep theo: luot 1 cua lan mo moi, opened_seq
        # cap nhat theo tin do.
        self._append_both(ME, [OTHER])
        ui_rounds, muse_rounds = self._both_rounds()
        self.assertEqual(ui_rounds, muse_rounds)
        self.assertEqual(ui_rounds[0][3], 1)
        self.assertEqual(ui_rounds[0][5], 7)  # opened_seq

    def test_two_pairs_do_not_stop_each_other(self):
        for sender, targets in [(ME, [OTHER]), (OTHER, [ME]),
                                (ME, [OTHER]), (OTHER, [ME]),
                                (ME, [OTHER])]:
            self._append_both(sender, targets)
        for sender, targets in [(THIRD, ["muse-bon"]),
                                ("muse-bon", [THIRD])]:
            self._append_both(sender, targets)
        ui_rounds, muse_rounds = self._both_rounds()
        self.assertEqual(ui_rounds, muse_rounds)
        self.assertEqual(len(ui_rounds), 2)
        states = {item[4] for item in ui_rounds}
        self.assertEqual(states, {"dong", "mo"})


# --- G-L6 ---------------------------------------------------------------

class ChatColorsOrderTest(unittest.TestCase):
    """G-L6: tai khoan them sau nhan mau theo thu tu xuat hien."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="center-sua-b-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "ui-config").mkdir()

    def _write_accounts_no_colors(self):
        accounts = {}
        for account_id in ("muse-chinh", "muse-phu", "muse-ba",
                           "muse-bon", "muse-nam", "muse-sau"):
            accounts[account_id] = {
                "display_name": ACCOUNT_NAMES[account_id],
                "center_participating": True}
        _write_json(self.root / "ui-config" / "accounts.json",
                    {"version": 1, "accounts": accounts})

    def test_late_accounts_get_colors_in_join_order(self):
        self._write_accounts_no_colors()
        colors = ui_store.center_chat_colors(self.root)
        self.assertEqual(colors["muse-chinh"], "#7c3aed")
        self.assertEqual(colors["muse-phu"], "#16a34a")
        self.assertEqual(colors["muse-ba"], "#c2410c")
        self.assertEqual(colors["muse-bon"], "#be185d")
        self.assertEqual(colors["muse-nam"], "#475569")
        # Het 3 mau them thi quay vong lai tu #c2410c.
        self.assertEqual(colors["muse-sau"], "#c2410c")
        self.assertEqual(colors["owner"], "#57534e")

    def test_fallback_enumerates_in_order(self):
        # Ghi truc tiep nhanh du phong: read_accounts tra ban ghi
        # chua co chat_color — moi tai khoan them sau phai nhan mau
        # khac nhau theo thu tu, khong phai tat ca extra_index=0.
        fake = {"accounts": {
            "muse-chinh": {"chat_color": "#7c3aed"},
            "muse-ba": {},
            "muse-bon": {},
            "muse-nam": {},
            "muse-sau": {}}}
        with mock.patch.object(ui_store, "read_accounts",
                               return_value=fake):
            colors = ui_store.center_chat_colors(self.root)
        self.assertEqual(colors["muse-ba"], "#c2410c")
        self.assertEqual(colors["muse-bon"], "#be185d")
        self.assertEqual(colors["muse-nam"], "#475569")
        self.assertEqual(colors["muse-sau"], "#c2410c")


# --- G-M1 ---------------------------------------------------------------

class RetryAllDeadLettersPagingTest(SettingsUiFixture):
    """G-M1: "Gui lai tat ca" lap het cac trang thu chet (>200)."""

    def _seed_dead(self, rows):
        path = self.root / "data" / "bot-a" / "replies.jsonl"
        path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n"
                                for row in rows), encoding="utf-8")

    def _dead_row(self, key, text):
        return {"reply_key": key, "bot_id": "bot-a", "chat_id": "c1",
                "chat_title": "Chat 1",
                "in_reply_to_event_key": "e-%s" % key,
                "sent_at": _iso_t3f(self.now), "status": "dead",
                "message_id": None, "kind": "text",
                "text_full": text, "caption": None,
                "error_class": "RETRYABLE_NETWORK", "retry_count": 6,
                "group_id": None, "retry_of": None}

    def _requests(self):
        path = self.root / "data" / "bot-a" / "retry_dead_requests.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in
                path.read_text(encoding="utf-8").splitlines()
                if line.strip()]

    def test_retry_all_covers_more_than_200_dead_letters(self):
        total = 250
        self._seed_dead([self._dead_row("k%03d" % index,
                                        "Tin chet %d" % index)
                         for index in range(total)])
        tips, total_found, _page, pages = ui_store.dead_letters(
            self.root, "bot-a", page=1, per_page=200)
        self.assertEqual(total_found, total)
        self.assertEqual(pages, 2)
        session_cookie, csrf = self.login()
        resp = self.post("/api/bots/bot-a/retry-dead", session_cookie,
                         csrf, {"retry_all": "1"})
        self.assertEqual(resp.status, 302)
        requests = self._requests()
        self.assertEqual(len(requests), total)
        self.assertEqual(
            {row["reply_key"] for row in requests},
            {"k%03d" % index for index in range(total)})
        self.assertEqual(len([a for a in self.audit_entries()
                              if a["action"] == "bot_retry_dead"]),
                         total)


# --- G-H3 ---------------------------------------------------------------

class BriefFileErrorBranchTest(unittest.TestCase):
    """G-H3: nhanh file loi trong brief — tra loi bang chu + noi ro
    ly do, khong im lang bo qua."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="center-sua-b-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "muse"
        self.now = time.time()

    def _root_with_file_message(self):
        file_meta = {"file_id": "f-abc123",
                     "file_name": "bao-cao.pdf",
                     "file_size": 52428800,
                     "sha256": "a" * 64}
        return _muse_root(self.root, [(
            1, _msg_record(sender="owner", to_account=[ME],
                           msg_id="m-000000000001",
                           created_at=_iso(self.now),
                           file_meta=file_meta))])

    def test_brief_tells_text_reply_with_reason_for_file(self):
        root = self._root_with_file_message()
        brief = center_chat_brief.build_brief(
            root, ME, "chung", [1], now=self.now)
        self.assertIn("bao-cao.pdf", brief)
        self.assertIn("File quá lớn/không tải được thì trả lời bằng "
                      "chữ và nói rõ lý do", brief)
        self.assertIn("File chỉ mở khi câu hỏi liên quan; file quá "
                      "lớn/không tải được thì trả lời bằng chữ và nói "
                      "rõ lý do.", brief)

    def test_brief_file_instruction_present_without_file(self):
        root = _muse_root(self.root, [(
            1, _msg_record(sender="owner", to_account=[ME],
                           msg_id="m-000000000001",
                           created_at=_iso(self.now)))])
        brief = center_chat_brief.build_brief(
            root, ME, "chung", [1], now=self.now)
        self.assertIn("File quá lớn/không tải được thì trả lời bằng "
                      "chữ và nói rõ lý do", brief)


# --- G-H5 ---------------------------------------------------------------

class DetectStuckChatsClaimTest(unittest.TestCase):
    """G-H5: phong dang co claim CU (worker dang tra loi) khong bao
    tac; claim MOI (vua lap ke hoach trong chu ky) thi van bao."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="center-sua-b-")
        self.addCleanup(self.tmp.cleanup)
        self.now = time.time()

    def _root_with_waiting(self, age_seconds=240, count=1):
        messages = []
        for index in range(count):
            messages.append((
                index + 1,
                _msg_record(sender="owner", mentions=[ME],
                            msg_id="m-%012d" % (index + 1),
                            created_at=_iso(self.now - age_seconds))))
        return _muse_root(Path(self.tmp.name) / "muse", messages)

    def _claim_room_at(self, root, claimed_now):
        # Gia lap worker da giu phong tu moc claimed_now (holder +
        # claimed_at ghi trong file claim).
        return center_claims.claim_room(
            root, ME, "chung", "worker-test", now=claimed_now)

    def test_claimed_room_not_reported_stuck(self):
        # Worker giu phong 5 phut (qua grace 60 giay) ma tin van
        # cho 4 phut -> khong bao tac oan.
        root = self._root_with_waiting(age_seconds=240, count=1)
        self.assertTrue(self._claim_room_at(root, self.now - 300))
        stuck = center_dispatcher.detect_stuck_chats(
            root, ME, deps={}, now=self.now)
        self.assertEqual(stuck, [])

    def test_fresh_claim_still_reported_stuck(self):
        # Claim vua lap trong chu ky nay (worker chua kip chay) thi
        # van bao tac — neu khong, run_planning (lap ke hoach roi
        # moi kiem tra tac trong cung chu ky) se khong bao gio bao
        # tac duoc.
        root = self._root_with_waiting(age_seconds=240, count=1)
        self.assertTrue(self._claim_room_at(root, self.now))
        stuck = center_dispatcher.detect_stuck_chats(
            root, ME, deps={}, now=self.now)
        self.assertEqual(len(stuck), 1)
        self.assertEqual(stuck[0]["room"], "chung")

    def test_unclaimed_room_still_reported_stuck(self):
        root = self._root_with_waiting(age_seconds=240, count=1)
        stuck = center_dispatcher.detect_stuck_chats(
            root, ME, deps={}, now=self.now)
        self.assertEqual(len(stuck), 1)
        self.assertEqual(stuck[0]["room"], "chung")
        self.assertEqual(stuck[0]["waiting_count"], 1)

    def test_claimed_room_with_many_waiting_not_reported(self):
        # >=3 tin/phong cung la tieu chi tac — nhung phong co claim
        # cu (worker dang lam) thi van khong bao.
        root = self._root_with_waiting(age_seconds=10, count=3)
        self.assertTrue(self._claim_room_at(root, self.now - 300))
        stuck = center_dispatcher.detect_stuck_chats(
            root, ME, deps={}, now=self.now)
        self.assertEqual(stuck, [])


if __name__ == "__main__":
    unittest.main()
