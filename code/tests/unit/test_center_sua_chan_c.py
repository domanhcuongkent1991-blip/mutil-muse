"""Test sua sau audit vong v0.6.0 (AUDIT-V060.md §2) — thanh vien C.

- NS-L2 (theo D14, QUYET-DINH-QUA-DEM-20-11.md): mo rong Luat 2 cho
  ca tin chu nhan co ``to_account`` — tin da ghi ro ``to_account``
  (du tu tai khoan Muse hay tu chu nhan qua o "Gui cho:") thi tag
  trong tin chi nhac ten, KHONG sinh viec. Chi go ``@ten`` ma KHONG
  dung "Gui cho:" (``to_account=None``) thi van sinh viec theo P2.
- NS-L3: danh sach rong ``[]`` chuan hoa ve ``None`` o diem vao cua
  ca 3 tang (store ``append_message``, receiver ``_center_message``,
  outbox ``validate_message_row``/``enqueue_message``) — schema ve 1,
  fingerprint khop ``None``, khong 409 oan khi gui lai cung
  ``client_key`` doi ``None``<->``[]``. KHONG sua trong
  ``_as_to_account_list()`` (receiver dung ``None`` lam tin hieu loi).

unittest, stdlib-only. Moi gia tri secret trong test deu la mau gia
dang ro rang ("TEST-FAKE-..."), khong secret that, khong noi dung
tin that.
"""

import ipaddress
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

sys.path.insert(0, str(REPO_ROOT / "muse-side"))
sys.path.insert(0, str(REPO_ROOT))

import center_outbox
from pc.center import center_store
from pc.center.center_store import (
    CenterStore,
    _as_to_account_list,
    _fingerprint_message,
    message_schema_version,
)
from pc.sync_receiver import receiver_main as receiver

ME = "muse-chinh"
OTHER = "muse-phu"
THIRD = "muse-ba"

PUSH_SECRET = "TEST-FAKE-CENTER-PUSH-CHINH"


def _write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def _write_accounts(root):
    accounts = {}
    for account_id in (ME, OTHER, THIRD):
        accounts[account_id] = {
            "display_name": "Muse %s" % account_id.split("-")[1],
            "center_participating": True,
        }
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


class StoreFixture(unittest.TestCase):
    """Fixture chi-store: test truc tiep CenterStore."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="center-sua-c-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        _write_accounts(self.root)
        self.store = CenterStore(self.root)
        self._msg_n = 0

    def _msg_id(self):
        self._msg_n += 1
        return "m-%012x" % self._msg_n

    def _append(self, from_account, body, to_account=None,
                room="chung", kind="hoi", client_key=None):
        return self.store.append_message(
            from_account, kind, to_account, None, body, self._msg_id(),
            room=room, client_key=client_key)


class TestLaw2OwnerD14(StoreFixture):
    """NS-L2 / D14: Luat 2 ap cho ca tin chu nhan co to_account."""

    def test_owner_with_to_account_list_creates_no_task(self):
        # (a) Chu nhan dung o "Gui cho:" (to_account=["muse-phu"])
        # + go @muse-phu trong noi dung -> tag chi nhac ten,
        # KHONG sinh viec.
        message, _dup = self._append(
            "owner", "@muse-phu xem giup viec nay",
            to_account=["muse-phu"])
        self.assertEqual(message["mentions"], ["muse-phu"])
        self.assertEqual(message["schema_version"], 4)
        self.assertEqual(message["to_account"], ["muse-phu"])
        self.assertEqual(self.store.list_tasks(), {})
        self.assertEqual(len(self.store.read_events()), 1)

    def test_owner_with_to_account_string_creates_no_task(self):
        # Dang luu chuoi cu (v1-v3) cung la "ghi ro to_account".
        self._append("owner", "@muse-phu xem giup viec nay",
                     to_account="muse-phu")
        self.assertEqual(self.store.list_tasks(), {})

    def test_owner_without_to_account_still_creates_task(self):
        # (b) Chu nhan CHI go @muse-phu, khong dung "Gui cho:"
        # (to_account=None) -> VAN sinh viec theo P2.
        message, _dup = self._append(
            "owner", "@muse-phu xem giup viec nay", to_account=None)
        self.assertEqual(message["mentions"], ["muse-phu"])
        tasks = self.store.list_tasks()
        self.assertEqual(len(tasks), 1)
        task = next(iter(tasks.values()))
        self.assertEqual(task["assigned_to"], ["muse-phu"])
        self.assertEqual(task["source_msg_id"], message["msg_id"])

    def test_muse_with_to_account_still_creates_no_task(self):
        # (c) Hoi quy: tin tu tai khoan Muse co to_account van
        # khong sinh viec nhu cu.
        message, _dup = self._append(
            ME, "@muse-phu, y cau la gi?", to_account=["muse-phu"])
        self.assertEqual(message["mentions"], ["muse-phu"])
        self.assertEqual(self.store.list_tasks(), {})

    def test_owner_resend_law2_message_creates_no_repair_task(self):
        # Gui lai cung msg_id: duong bu CHAN-1 (diem goi :1338)
        # cung ton trong Luat 2 mo rong — khong tao viec bu cho
        # tin chu nhan da ghi ro to_account.
        _msg, _dup = self._append(
            "owner", "@muse-phu xem giup viec nay",
            to_account=["muse-phu"])
        msg_id = self.store.read_events()[0].get("msg_id")
        _msg2, duplicate2 = self.store.append_message(
            "owner", "hoi", ["muse-phu"], None,
            "@muse-phu xem giup viec nay", msg_id)
        self.assertTrue(duplicate2)
        self.assertEqual(self.store.list_tasks(), {})

    def test_owner_rebuild_does_not_repair_law2_message(self):
        # Rebuild (diem goi :2717) khong tao viec bu cho tin chu
        # nhan da ghi ro to_account.
        self._append("owner", "@muse-phu xem giup viec nay",
                     to_account=["muse-phu"])
        result = self.store.rebuild_tasks_state()
        self.assertEqual(result.get("tag_repaired"), 0)
        self.assertEqual(self.store.list_tasks(), {})


class TestEmptyToAccountStore(StoreFixture):
    """NS-L3 tang store: [] -> None o diem vao append_message."""

    def test_empty_list_stored_as_none_with_schema_1(self):
        message, duplicate = self._append(
            ME, "Hoi chung", to_account=[])
        self.assertFalse(duplicate)
        self.assertIsNone(message["to_account"])
        self.assertEqual(message["schema_version"], 1)

    def test_empty_list_fingerprint_matches_none(self):
        # Sau chuan hoa o diem vao, ban ghi [] va ban ghi None co
        # cung fingerprint (khong con 409 oan doi None<->[]).
        message, _dup = self._append(
            ME, "Cung noi dung", to_account=[])
        stored = self.store.read_events()[0]["record"]
        self.assertEqual(
            _fingerprint_message(stored),
            _fingerprint_message({
                "kind": "hoi", "body": "Cung noi dung",
                "room": "chung", "task_id": None,
                "to_account": None, "file_id": None}))
        self.assertEqual(message["msg_id"], stored["msg_id"])

    def test_resend_same_client_key_empty_then_none_no_409(self):
        self._append(ME, "Cung noi dung", to_account=[],
                     client_key="ck-ns-l3-1")
        _msg2, duplicate2 = self.store.append_message(
            ME, "hoi", None, None, "Cung noi dung",
            self._msg_id(), client_key="ck-ns-l3-1")
        self.assertTrue(duplicate2)
        self.assertEqual(len(self.store.read_events()), 1)

    def test_resend_same_client_key_none_then_empty_no_409(self):
        self._append(ME, "Cung noi dung", to_account=None,
                     client_key="ck-ns-l3-2")
        _msg2, duplicate2 = self.store.append_message(
            ME, "hoi", [], None, "Cung noi dung",
            self._msg_id(), client_key="ck-ns-l3-2")
        self.assertTrue(duplicate2)
        self.assertEqual(len(self.store.read_events()), 1)

    def test_as_to_account_list_still_keeps_empty_list(self):
        # Rang buoc audit: KHONG sua trong _as_to_account_list()
        # (receiver dung None lam tin hieu loi) — ham nay van tra
        # [] cho [] nhu cu; viec chuan hoa chi xay ra o diem vao.
        self.assertEqual(_as_to_account_list([]), [])
        self.assertIsNone(_as_to_account_list(None))
        # message_schema_version truc tiep van phan biet []/None
        # (chi diem vao append_message chuan hoa) — ghim de sau
        # nay khong ai "sua gon" nham cho nay.
        self.assertEqual(
            message_schema_version("chung", None, False, []), 4)
        self.assertEqual(
            message_schema_version("chung", None, False, None), 1)


class ReceiverFixture(unittest.TestCase):
    """Fixture HTTP that: receiver tren localhost (chi duong
    /v1/center/<account>/messages)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="center-sua-c-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "secrets").mkdir(parents=True)
        (self.root / "ui-config").mkdir(parents=True)
        _write_accounts(self.root)
        (self.root / "secrets"
         / ("center-%s.push_secret" % ME)).write_text(
             PUSH_SECRET + "\n")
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

    def _push(self, account, to_account):
        return _http(self.rc_port, "POST",
                     "/v1/center/%s/messages" % account, payload={
                         "msg_id": self._msg_id(), "kind": "hoi",
                         "to_account": to_account, "task_id": None,
                         "body": "Hoi thao luan", "room": "chung"},
                     secret=PUSH_SECRET)


class TestEmptyToAccountReceiver(ReceiverFixture):
    """NS-L3 tang receiver: [] -> None o diem vao _center_message."""

    def test_empty_list_accepted_and_stored_as_none(self):
        status, body = self._push(ME, [])
        self.assertEqual(status, 200, body)
        record = self.store.read_events()[0]["record"]
        self.assertIsNone(record["to_account"])
        self.assertEqual(record["schema_version"], 1)

    def test_none_broadcast_still_accepted(self):
        # Gui chung dang None van 200 nhu cu (khong doi hanh vi).
        status, body = self._push(ME, None)
        self.assertEqual(status, 200, body)
        record = self.store.read_events()[0]["record"]
        self.assertIsNone(record["to_account"])
        self.assertEqual(record["schema_version"], 1)

    def test_wrong_type_still_400_bad_to_account(self):
        # Tin hieu loi None ben trong khoi kiem tra van giu nguyen:
        # kieu la (khong phai None/chuoi/danh sach) -> 400.
        status, body = self._push(ME, 123)
        self.assertEqual(status, 400)
        self.assertEqual(body.get("error"), "bad_to_account")
        self.assertEqual(len(self.store.read_events()), 0)


class OutboxFixture(unittest.TestCase):
    """Fixture phia Muse: outbox (khong server)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="center-sua-c-")
        self.addCleanup(self.tmp.cleanup)
        self.muse_root = Path(self.tmp.name) / "muse"
        self.muse_root.mkdir()


class TestEmptyToAccountOutbox(OutboxFixture):
    """NS-L3 tang outbox: [] -> None o validate + enqueue."""

    def _base_row(self):
        return {"kind": "hoi", "msg_id": "m-000000000001",
                "body": "Hoi", "to_account": []}

    def test_validate_empty_list_becomes_none_no_errors(self):
        row = self._base_row()
        self.assertEqual(center_outbox.validate_message_row(row), [])
        self.assertIsNone(row["to_account"])

    def test_validate_other_values_unchanged(self):
        base = self._base_row()
        self.assertEqual(center_outbox.validate_message_row(
            dict(base, to_account=["muse-phu"])), [])
        self.assertEqual(center_outbox.validate_message_row(
            dict(base, to_account="muse-phu")), [])
        self.assertEqual(center_outbox.validate_message_row(
            dict(base, to_account=None)), [])
        # Kieu la van loi nhu cu.
        self.assertTrue(center_outbox.validate_message_row(
            dict(base, to_account=123)))

    def test_enqueue_empty_list_stores_none(self):
        row = center_outbox.enqueue_message(
            self.muse_root, ME, "hoi", "Hoi chung", to_account=[])
        self.assertIsNone(row["to_account"])
        rows, total, _skipped = center_outbox.read_outbox(self.muse_root)
        self.assertEqual(total, 1)
        self.assertIsNone(rows[0][1]["to_account"])

    def test_enqueue_none_still_none(self):
        row = center_outbox.enqueue_message(
            self.muse_root, ME, "hoi", "Hoi chung", to_account=None)
        self.assertIsNone(row["to_account"])


if __name__ == "__main__":
    unittest.main()
