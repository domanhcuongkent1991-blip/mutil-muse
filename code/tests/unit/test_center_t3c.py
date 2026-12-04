#!/usr/bin/env python3
"""Test dot T3c (v0.3.0): phong chat rieng tung tai khoan + huy hieu
chua doc + kho nhap theo phong + quyen file theo phong.

unittest, stdlib-only, HTTP that tren localhost (gateway + receiver
chay trong tien trinh) + UI qua UiApp truc tiep + phia Muse qua
outbox that. Moi gia tri secret trong test deu la mau gia dang ro
rang ("TEST-FAKE-..."), khong secret that, khong noi dung tin that.
File dinh kem trong test chi la bytes gia.
"""

import hashlib
import ipaddress
import json
import re
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlencode

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "muse-side"))
sys.path.insert(0, str(REPO_ROOT))

import center_fetcher  # noqa: E402
import center_outbox  # noqa: E402
from pc.center import center_store  # noqa: E402
from pc.gateway import gateway_main as gateway  # noqa: E402
from pc.sync_receiver import receiver_main as receiver  # noqa: E402
from pc.ui import ui_app, ui_auth, ui_pages  # noqa: E402
from pc.ui.ui_static import APP_CSS, APP_JS  # noqa: E402

FETCH_CHINH = "TEST-FAKE-CENTER-FETCH-CHINH"
PUSH_CHINH = "TEST-FAKE-CENTER-PUSH-CHINH"
FETCH_PHU = "TEST-FAKE-CENTER-FETCH-PHU"
PUSH_PHU = "TEST-FAKE-CENTER-PUSH-PHU"
FETCH_NGOAI = "TEST-FAKE-CENTER-FETCH-NGOAI"
PUSH_NGOAI = "TEST-FAKE-CENTER-PUSH-NGOAI"
DUE = "2026-11-25T10:00:00+07:00"
PASSWORD = "Test-Pass-123"


def _build_multipart(fields, files, boundary="----TESTC"):
    """Dung body multipart/form-data.

    fields: [(name, value)]; files: [(field, filename, data_bytes)].
    Tra ve (body_bytes, content_type)."""
    out = b""
    for name, value in fields:
        out += b"--" + boundary.encode() + b"\r\n"
        out += ('Content-Disposition: form-data; name="%s"\r\n\r\n'
                % name).encode()
        out += value.encode("utf-8") + b"\r\n"
    for field, filename, data in files:
        out += b"--" + boundary.encode() + b"\r\n"
        out += ('Content-Disposition: form-data; name="%s"; '
                'filename="%s"\r\n'
                "Content-Type: application/octet-stream\r\n\r\n"
                % (field, filename)).encode()
        out += data + b"\r\n"
    out += b"--" + boundary.encode() + b"--\r\n"
    return out, "multipart/form-data; boundary=%s" % boundary


def _http_raw(port, method, path, body=None, headers=None):
    """HTTP that, tra ve (status, raw_bytes, headers)."""
    url = "http://127.0.0.1:%d%s" % (port, path)
    req = urllib.request.Request(url, data=body, headers=headers or {},
                                 method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read(), resp.headers
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), exc.headers


def _http_json(port, method, path, payload=None, secret=None, raw=None,
               content_type="application/json"):
    """HTTP that, tra ve (status, parsed_json_or_raw, headers)."""
    body = raw if raw is not None else (
        json.dumps(payload).encode("utf-8") if payload is not None
        else None)
    headers = {"Content-Type": content_type}
    if secret is not None:
        headers["Authorization"] = "Bearer %s" % secret
    status, data, resp_headers = _http_raw(port, method, path, body,
                                           headers)
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        parsed = {"raw": data}
    return status, parsed, resp_headers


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


def _write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def _build_http_root(tmp):
    root = Path(tmp)
    (root / "secrets").mkdir(parents=True)
    (root / "ui-config").mkdir(parents=True)
    (root / "data" / "bot-a").mkdir(parents=True)
    (root / "registry.json").write_text(json.dumps({
        "version": 1,
        "bots": {"bot-a": {"bot_id": "bot-a", "platform": "zalo"}}}))
    (root / "secrets" / "bot-a.sync_secret").write_text(
        "TEST-FAKE-SYNC-BOT-A\n")
    (root / "ui-config" / "accounts.json").write_text(json.dumps({
        "accounts": {
            "muse-chinh": {"display_name": "Muse chinh",
                           "center_participating": True},
            "muse-phu": {"display_name": "Muse phu",
                         "center_participating": True},
            "muse-ngoai": {"display_name": "Ngoai",
                           "center_participating": False},
        }}))
    for account, fetch, push in (
            ("muse-chinh", FETCH_CHINH, PUSH_CHINH),
            ("muse-phu", FETCH_PHU, PUSH_PHU),
            ("muse-ngoai", FETCH_NGOAI, PUSH_NGOAI)):
        (root / "secrets" / ("center-%s.fetch_secret" % account)
         ).write_text(fetch + "\n")
        (root / "secrets" / ("center-%s.push_secret" % account)
         ).write_text(push + "\n")
    return root


# ---------------------------------------------------------------------------
# Store: schema v3 + phong + nhap + huy hieu + quyen file
# ---------------------------------------------------------------------------

class TestStoreRooms(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = center_store.CenterStore(self.tmp.name)
        self.accounts = {
            "muse-chinh": {"display_name": "Muse chinh",
                           "center_participating": True},
            "muse-phu": {"display_name": "Muse phu",
                         "center_participating": True},
            "muse-ngoai": {"display_name": "Ngoai",
                           "center_participating": False},
        }

    def test_parse_room(self):
        self.assertEqual(center_store.parse_room(None), "chung")
        self.assertEqual(center_store.parse_room(""), "chung")
        self.assertEqual(center_store.parse_room("chung"), "chung")
        self.assertEqual(center_store.parse_room("dm:muse-phu"),
                         "dm:muse-phu")
        for bad in ("dm:", "dm:ABC", "DM:muse-phu", "chungx",
                    "dm:muse phu", "dm:muse-phu/extra"):
            with self.assertRaises(center_store.CenterError) as ctx:
                center_store.parse_room(bad)
            self.assertEqual(ctx.exception.http_status, 400)
            self.assertEqual(ctx.exception.error, "bad_room")

    def test_schema_version_rules(self):
        # 1 = chi text, khung chung; 2 = co file; 3 = phong rieng
        # hoac co mentions; mentions rong/null khong tang version.
        cases = [
            (("chung", None, False), 1),
            (("chung", None, True), 2),
            (("dm:muse-phu", None, False), 3),
            (("dm:muse-phu", None, True), 3),  # quy tac 3 thang 2
            (("chung", ["muse-phu"], False), 3),
            (("chung", [], False), 1),
            (("chung", None, False), 1),
        ]
        for args, expected in cases:
            self.assertEqual(
                center_store.message_schema_version(*args), expected,
                args)

    def test_append_message_room_default_and_v3(self):
        msg, _dup = self.store.append_message(
            "owner", "hoi", None, None, "hoi chung", "m-cccccccc0001")
        self.assertEqual(msg["room"], "chung")
        self.assertEqual(msg["schema_version"], 1)
        msg, _dup = self.store.append_message(
            "muse-phu", "hoi", None, None, "hoi rieng", "m-cccccccc0002",
            room="dm:muse-phu")
        self.assertEqual(msg["room"], "dm:muse-phu")
        self.assertEqual(msg["schema_version"], 3)
        meta = self.store.save_file("muse-phu", "a.pdf", b"x")
        msg, _dup = self.store.append_message(
            "muse-phu", "bao-cao", None, None, "", "m-cccccccc0003",
            file_id=meta["file_id"])
        self.assertEqual(msg["room"], "chung")
        self.assertEqual(msg["schema_version"], 2)
        # Mentions sai kieu -> 400.
        with self.assertRaises(center_store.CenterError) as ctx:
            self.store.append_message(
                "owner", "hoi", None, None, "x", "m-cccccccc0004",
                mentions="muse-phu")
        self.assertEqual(ctx.exception.error, "bad_mentions")

    def test_old_message_defaults_to_chung(self):
        # Tin cu (v1) khong ghi room: doc lai mac dinh "chung"
        # (ca feed lan ben doc truc tiep).
        events_path = Path(self.tmp.name) / "data" / "center" \
            / "events.jsonl"
        events_path.parent.mkdir(parents=True, exist_ok=True)
        events_path.write_text(json.dumps({
            "seq": 1, "at": "2026-11-19T00:00:00+07:00",
            "kind": "message", "msg_id": "m-cccccccc0001",
            "record": {"from_account": "owner", "kind": "hoi",
                       "to_account": None, "task_id": None,
                       "body": "tin cu", "file": None,
                       "schema_version": 1},
        }, ensure_ascii=False) + "\n", encoding="utf-8")
        feed, _latest, _floor = self.store.get_feed(0)
        self.assertEqual(len(feed), 1)
        self.assertEqual(feed[0]["record"]["room"], "chung")
        feed_chung, _, _ = self.store.get_feed(0, room="chung")
        self.assertEqual(len(feed_chung), 1)
        feed_phu, _, _ = self.store.get_feed(0, room="dm:muse-phu")
        self.assertEqual(len(feed_phu), 0)

    def test_get_feed_room_filter_and_tasks_not_room_bound(self):
        self.store.append_message("owner", "hoi", None, None,
                                  "chung 1", "m-cccccccc0011")
        self.store.append_message("muse-phu", "hoi", None, None,
                                  "rieng phu", "m-cccccccc0012",
                                  room="dm:muse-phu")
        self.store.append_message("muse-chinh", "hoi", None, None,
                                  "rieng chinh", "m-cccccccc0013",
                                  room="dm:muse-chinh")
        task, _dup = self.store.create_task(
            "owner", "Viec", "noi dung", "nghien-cuu", "muse-phu",
            DUE, "key-t3c-1")
        # Khong loc: thay het (3 tin + 1 viec + 1 tin giao-viec tu
        # sinh khi tao viec, luon o khung chung).
        feed, _latest, _floor = self.store.get_feed(0)
        self.assertEqual(len(feed), 5)
        # Loc phong: chi tin cua phong do.
        feed, _, _ = self.store.get_feed(0, room="chung")
        bodies = [e["record"]["body"] for e in feed
                  if e["kind"] == "message"]
        self.assertEqual(bodies[0], "chung 1")
        self.assertEqual(len(bodies), 2)  # + tin giao-viec tu sinh
        feed, _, _ = self.store.get_feed(0, room="dm:muse-phu")
        self.assertEqual([e["record"]["body"] for e in feed
                          if e["kind"] == "message"], ["rieng phu"])
        # Viec KHONG theo phong: co mat trong moi feed loc phong.
        feed, _, _ = self.store.get_feed(0, room="dm:muse-phu")
        self.assertEqual([e["kind"] for e in feed],
                         ["message", "task"])
        self.assertEqual(feed[1]["task_id"], task["task_id"])
        # visible_rooms: chi chung + phong cua minh.
        feed, _, _ = self.store.get_feed(
            0, visible_rooms={"chung", "dm:muse-phu"})
        bodies = [e["record"]["body"] for e in feed
                  if e["kind"] == "message"
                  and e["record"].get("kind") == "hoi"]
        self.assertEqual(bodies, ["chung 1", "rieng phu"])
        # Gioi han ap cho danh sach DA LOC (quet het log neu can).
        feed, _, _ = self.store.get_feed(
            0, limit=1, room="dm:muse-phu")
        self.assertEqual(len(feed), 1)
        self.assertEqual(feed[0]["record"]["body"], "rieng phu")

    def test_list_rooms(self):
        rooms = self.store.list_rooms(self.accounts)
        self.assertEqual([r["room"] for r in rooms],
                         ["chung", "dm:muse-chinh", "dm:muse-phu"])
        self.assertFalse(any(r.get("archived") for r in rooms))
        # Chua tham gia + khong co tin -> khong co phong.
        self.assertNotIn("dm:muse-ngoai", [r["room"] for r in rooms])
        # Tam ngung/g co tin trong phong -> phong luu tru.
        self.store.append_message("muse-phu", "hoi", None, None,
                                  "tin truoc khi ngung", "m-cccccccc0021",
                                  room="dm:muse-phu")
        accounts = dict(self.accounts)
        accounts["muse-phu"] = {"display_name": "Muse phu",
                                "center_participating": False}
        rooms = self.store.list_rooms(accounts)
        phu = next(r for r in rooms if r["room"] == "dm:muse-phu")
        self.assertTrue(phu["archived"])
        # Chua tham gia nhung CO tin cu trong phong -> cung luu tru
        # (chi chu nhan xem lai).
        self.store.append_message("muse-ngoai", "hoi", None, None,
                                  "tin cu ngoai", "m-cccccccc0022",
                                  room="dm:muse-ngoai")
        rooms = self.store.list_rooms(self.accounts)
        ngoai = next(r for r in rooms if r["room"] == "dm:muse-ngoai")
        self.assertTrue(ngoai["archived"])

    def test_rejoin_reopens_same_room_with_old_messages(self):
        # (NS-A01 — audit T3c) Tham gia lai mo LAI cung phong
        # dm:<account_id> (khoa phong la account_id, khong co the
        # he phong): tin cu con, chi tai khoan do + chu nhan thay.
        # Chu thiet ke "mo phong moi" se duoc sua theo hanh vi nay
        # o buoi soat sang 20/11 — test khoa hanh vi da code.
        self.store.append_message("muse-phu", "hoi", None, None,
                                  "tin truoc khi ngung", "m-cccccccc0031",
                                  room="dm:muse-phu")
        accounts = dict(self.accounts)
        accounts["muse-phu"] = {"display_name": "Muse phu",
                                "center_participating": False}
        rooms = self.store.list_rooms(accounts)
        phu = next(r for r in rooms if r["room"] == "dm:muse-phu")
        self.assertTrue(phu["archived"])
        # Tham gia lai: cung phong, het luu tru, tin cu con.
        rooms = self.store.list_rooms(self.accounts)
        phu = next(r for r in rooms if r["room"] == "dm:muse-phu")
        self.assertFalse(phu["archived"])
        feed, _, _ = self.store.get_feed(0, room="dm:muse-phu")
        self.assertEqual([e["record"]["body"] for e in feed
                          if e.get("kind") == "message"],
                         ["tin truoc khi ngung"])
        # Chi tai khoan do thay: feed cua muse-chinh khong co tin nay.
        feed, _, _ = self.store.get_feed(
            0, visible_rooms={"chung", "dm:muse-chinh"})
        self.assertEqual([e["record"]["body"] for e in feed
                          if e.get("kind") == "message"], [])

    def test_drafts_per_room(self):
        self.assertEqual(self.store.get_draft("chung"), "")
        self.store.save_draft("chung", "nháp chung")
        self.store.save_draft("dm:muse-phu", "nháp riêng")
        self.assertEqual(self.store.get_draft("chung"), "nháp chung")
        self.assertEqual(self.store.get_draft("dm:muse-phu"),
                         "nháp riêng")
        # Luu rong -> xoa muc, khong anh huong phong khac.
        self.store.save_draft("chung", "")
        self.assertEqual(self.store.get_draft("chung"), "")
        self.assertEqual(self.store.get_draft("dm:muse-phu"),
                         "nháp riêng")
        self.store.delete_draft("dm:muse-phu")
        self.assertEqual(self.store.get_draft("dm:muse-phu"), "")

    def test_read_state_unread_counts(self):
        self.store.append_message("muse-phu", "hoi", None, None,
                                  "tin phu 1", "m-cccccccc0031",
                                  room="dm:muse-phu")
        self.store.append_message("muse-phu", "hoi", None, None,
                                  "tin phu 2", "m-cccccccc0032",
                                  room="dm:muse-phu")
        self.store.append_message("owner", "hoi", None, None,
                                  "tin chu nhan", "m-cccccccc0033",
                                  room="dm:muse-phu")
        self.store.append_message("muse-chinh", "hoi", None, None,
                                  "tin chinh", "m-cccccccc0034",
                                  room="dm:muse-chinh")
        counts = self.store.room_unread_counts()
        # Chi dem tin cua tai khoan khac (from != owner), theo phong.
        self.assertEqual(counts["dm:muse-phu"], 2)
        self.assertEqual(counts["dm:muse-chinh"], 1)
        self.assertEqual(counts.get("chung", 0), 0)
        # Moc chi tang khong giam.
        self.store.mark_room_read("dm:muse-phu", 2)
        self.assertEqual(self.store.room_unread_counts()["dm:muse-phu"],
                         0)
        self.store.mark_room_read("dm:muse-phu", 1)
        self.assertEqual(self.store.get_read_watermark("dm:muse-phu"), 2)
        # Phong khac khong anh huong.
        self.assertEqual(self.store.room_unread_counts()["dm:muse-chinh"],
                         1)

    def test_file_visible_rooms(self):
        meta = self.store.save_file("muse-phu", "a.pdf", b"x")
        # Chua co tin tham chieu -> chi nguoi tai len thay.
        self.assertIsNone(self.store.file_visible_rooms(meta["file_id"]))
        self.store.append_message("muse-phu", "hoi", None, None,
                                  "kem file", "m-cccccccc0041",
                                  file_id=meta["file_id"],
                                  room="dm:muse-phu")
        self.assertEqual(self.store.file_visible_rooms(meta["file_id"]),
                         {"dm:muse-phu"})
        meta2 = self.store.save_file("owner", "b.pdf", b"y")
        self.store.append_message("owner", "hoi", None, None,
                                  "kem file chung", "m-cccccccc0042",
                                  file_id=meta2["file_id"])
        self.assertEqual(self.store.file_visible_rooms(meta2["file_id"]),
                         {"chung"})


# ---------------------------------------------------------------------------
# HTTP: receiver kiem tra quyen phong + gateway feed loc phong
# ---------------------------------------------------------------------------

class T3cHttpFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = _build_http_root(self.tmp.name)
        self.networks = [ipaddress.ip_network("127.0.0.0/8"),
                         ipaddress.ip_network("::1/128")]
        self.gw_ctx = gateway.GatewayContext(
            self.root, self.networks, log_fn=lambda msg: None)
        self.gw_server, self.gw_port, self.gw_thread = _serve(
            lambda: gateway.make_server(self.gw_ctx, "127.0.0.1", 0))
        self.addCleanup(_stop, self.gw_server, self.gw_thread)
        self.rc_ctx = receiver.ReceiverContext(
            self.root, self.networks, log_fn=lambda msg: None, min_gap=0)
        self.rc_server, self.rc_port, self.rc_thread = _serve(
            lambda: receiver.make_server(self.rc_ctx, "127.0.0.1", 0))
        self.addCleanup(_stop, self.rc_server, self.rc_thread)
        self.store = center_store.CenterStore(self.root)

    def rc_post_json(self, path, payload, secret=PUSH_CHINH):
        return _http_json(self.rc_port, "POST", path, payload=payload,
                          secret=secret)

    def rc_msg(self, account, payload, secret):
        return self.rc_post_json(
            "/v1/center/%s/messages" % account, payload, secret=secret)

    def gw_feed(self, account, secret, query=""):
        return _http_json(
            self.gw_port, "GET",
            "/v1/center/%s/feed%s" % (account, query), secret=secret)

    def gw_get_raw(self, path, secret=FETCH_PHU):
        headers = {}
        if secret is not None:
            headers["Authorization"] = "Bearer %s" % secret
        return _http_raw(self.gw_port, "GET", path, headers=headers)

    def seed_messages(self):
        self.store.append_message("owner", "hoi", None, None,
                                  "chung 1", "m-cccccccc1011")
        self.store.append_message("muse-phu", "hoi", None, None,
                                  "rieng phu", "m-cccccccc1012",
                                  room="dm:muse-phu")
        self.store.append_message("muse-chinh", "hoi", None, None,
                                  "rieng chinh", "m-cccccccc1013",
                                  room="dm:muse-chinh")

    def feed_bodies(self, body):
        return [e["record"]["body"] for e in body["events"]
                if e.get("kind") == "message"]

class TestReceiverRooms(T3cHttpFixture):
    def test_send_to_own_dm_ok(self):
        status, body, _ = self.rc_msg("muse-phu", {
            "msg_id": "m-cccccccc1021", "kind": "hoi", "to_account": None,
            "task_id": None, "body": "hoi rieng",
            "room": "dm:muse-phu"}, secret=PUSH_PHU)
        self.assertEqual(status, 200, body)
        self.assertFalse(body["duplicate"])
        _status, feed, _ = self.gw_feed("muse-phu", FETCH_PHU,
                                        "?since=0")
        self.assertEqual(self.feed_bodies(feed), ["hoi rieng"])
        self.assertEqual(feed["events"][0]["record"]["room"],
                         "dm:muse-phu")
        self.assertEqual(feed["events"][0]["record"]["schema_version"],
                         3)

    def test_send_to_other_dm_403_writes_nothing(self):
        status, body, _ = self.rc_msg("muse-phu", {
            "msg_id": "m-cccccccc1022", "kind": "hoi", "to_account": None,
            "task_id": None, "body": "len phong nguoi khac",
            "room": "dm:muse-chinh"}, secret=PUSH_PHU)
        self.assertEqual((status, body.get("error")),
                         (403, "room_forbidden"))
        _status, feed, _ = self.gw_feed("muse-phu", FETCH_PHU,
                                        "?since=0")
        self.assertEqual(self.feed_bodies(feed), [])

    def test_send_to_archived_dm_403_not_participating(self):
        # muse-ngoai chua tham gia (co tat) -> phong luu tru.
        status, body, _ = self.rc_msg("muse-phu", {
            "msg_id": "m-cccccccc1023", "kind": "hoi", "to_account": None,
            "task_id": None, "body": "len phong luu tru",
            "room": "dm:muse-ngoai"}, secret=PUSH_PHU)
        self.assertEqual((status, body.get("error")),
                         (403, "not_participating"))
        # Tai khoan khong ton tai -> 403 chung, khong lo ly do.
        status, body, _ = self.rc_msg("muse-phu", {
            "msg_id": "m-cccccccc1024", "kind": "hoi", "to_account": None,
            "task_id": None, "body": "x",
            "room": "dm:muse-khong-co"}, secret=PUSH_PHU)
        self.assertEqual((status, body.get("error")),
                         (403, "room_forbidden"))
        self.assertEqual(len(self.store.read_events()), 0)

    def test_bao_cao_in_dm_400_chung_ok(self):
        status, body, _ = self.rc_msg("muse-phu", {
            "msg_id": "m-cccccccc1025", "kind": "bao-cao",
            "to_account": None, "task_id": None, "body": "bao cao",
            "room": "dm:muse-phu"}, secret=PUSH_PHU)
        self.assertEqual(status, 400, body)
        status, body, _ = self.rc_msg("muse-phu", {
            "msg_id": "m-cccccccc1026", "kind": "bao-cao",
            "to_account": None, "task_id": None, "body": "bao cao"},
            secret=PUSH_PHU)
        self.assertEqual(status, 200, body)
        _status, feed, _ = self.gw_feed("muse-phu", FETCH_PHU,
                                        "?since=0")
        self.assertEqual(feed["events"][0]["record"]["room"], "chung")

    def test_bad_room_400(self):
        for bad in ("dm:", "DM:muse-phu", "chungx", "dm:muse phu"):
            status, body, _ = self.rc_msg("muse-phu", {
                "msg_id": "m-cccccccc1027", "kind": "hoi",
                "to_account": None, "task_id": None, "body": "x",
                "room": bad}, secret=PUSH_PHU)
            self.assertEqual((status, body.get("error")),
                             (400, "bad_room"), bad)
        self.assertEqual(len(self.store.read_events()), 0)

    def test_sender_not_participating_messages_and_status(self):
        # Nguoi gui chua tham gia -> /messages 403 not_participating.
        status, body, _ = self.rc_msg("muse-ngoai", {
            "msg_id": "m-cccccccc1028", "kind": "hoi", "to_account": None,
            "task_id": None, "body": "toi chua tham gia"},
            secret=PUSH_NGOAI)
        self.assertEqual((status, body.get("error")),
                         (403, "not_participating"))
        # Nguoi gui chua tham gia -> /status cung 403.
        task, _dup = self.store.create_task(
            "owner", "Viec", "noi dung", "nghien-cuu", "muse-phu",
            DUE, "key-t3c-2")
        status, body, _ = self.rc_post_json(
            "/v1/center/muse-ngoai/tasks/%s/status" % task["task_id"],
            {"to_status": "da-nhan", "note": None, "client_key": "s1"},
            secret=PUSH_NGOAI)
        self.assertEqual((status, body.get("error")),
                         (403, "not_participating"))
        # Nguoi duoc giao (dang tham gia) doi trang thai duoc.
        status, body, _ = self.rc_post_json(
            "/v1/center/muse-phu/tasks/%s/status" % task["task_id"],
            {"to_status": "da-nhan", "note": None, "client_key": "s2"},
            secret=PUSH_PHU)
        self.assertEqual(status, 200, body)


class TestGatewayRooms(T3cHttpFixture):
    def test_feed_room_param(self):
        self.seed_messages()
        # Phu khong kem room: chung + phong cua minh, khong thay
        # phong chinh.
        _status, feed, _ = self.gw_feed("muse-phu", FETCH_PHU,
                                        "?since=0")
        self.assertEqual(self.feed_bodies(feed),
                         ["chung 1", "rieng phu"])
        # Xin dung phong cua minh.
        _status, feed, _ = self.gw_feed(
            "muse-phu", FETCH_PHU, "?since=0&room=dm:muse-phu")
        self.assertEqual(self.feed_bodies(feed), ["rieng phu"])
        # Xin phong nguoi khac -> 403 (khong loc lang le, khong 404).
        status, body, _ = self.gw_feed(
            "muse-phu", FETCH_PHU, "?since=0&room=dm:muse-chinh")
        self.assertEqual((status, body.get("error")),
                         (403, "room_forbidden"))
        # Xin phong khong ton tai -> 403 chung.
        status, body, _ = self.gw_feed(
            "muse-phu", FETCH_PHU, "?since=0&room=dm:muse-khong-co")
        self.assertEqual((status, body.get("error")),
                         (403, "room_forbidden"))
        # Room sai mau -> 400.
        status, body, _ = self.gw_feed(
            "muse-phu", FETCH_PHU, "?since=0&room=dm:")
        self.assertEqual((status, body.get("error")),
                         (400, "bad_room"))
        # Chinh thay chung + phong cua minh.
        _status, feed, _ = self.gw_feed("muse-chinh", FETCH_CHINH,
                                        "?since=0")
        self.assertEqual(self.feed_bodies(feed),
                         ["chung 1", "rieng chinh"])

    def test_feed_task_visible_in_every_room(self):
        self.seed_messages()
        task, _dup = self.store.create_task(
            "owner", "Viec", "noi dung", "nghien-cuu", "muse-phu",
            DUE, "key-t3c-3")
        _status, feed, _ = self.gw_feed(
            "muse-phu", FETCH_PHU, "?since=0&room=dm:muse-phu")
        kinds = [e["kind"] for e in feed["events"]]
        self.assertEqual(kinds, ["message", "task"])
        self.assertEqual(feed["events"][1]["task_id"], task["task_id"])

    def test_file_in_other_room_404(self):
        # Phu tai file + gui tin kem file vao phong rieng cua minh.
        body, ctype = _build_multipart(
            [], [("file", "rieng.pdf", b"noi dung rieng")])
        status, data, _ = _http_raw(
            self.rc_port, "POST", "/v1/center/muse-phu/files",
            body=body, headers={
                "Content-Type": ctype,
                "Authorization": "Bearer %s" % PUSH_PHU})
        self.assertEqual(status, 200, data)
        meta = json.loads(data.decode("utf-8"))
        status, resp, _ = self.rc_msg("muse-phu", {
            "msg_id": "m-cccccccc1031", "kind": "hoi", "to_account": None,
            "task_id": None, "body": "kem file",
            "file_id": meta["file_id"], "room": "dm:muse-phu"},
            secret=PUSH_PHU)
        self.assertEqual(status, 200, resp)
        path = "/v1/center/muse-phu/files/%s" % meta["file_id"]
        # Nguoi trong phong tai duoc.
        status, raw, _ = self.gw_get_raw(path, secret=FETCH_PHU)
        self.assertEqual((status, raw), (200, b"noi dung rieng"))
        # Tai khoan khac (chinh) xin file trong phong phu -> 404 chung.
        status, _raw, _ = _http_raw(
            self.gw_port, "GET",
            "/v1/center/muse-chinh/files/%s" % meta["file_id"],
            headers={"Authorization": "Bearer %s" % FETCH_CHINH})
        self.assertEqual(status, 404)

    def test_file_without_message_only_uploader(self):
        body, ctype = _build_multipart(
            [], [("file", "chua-gan.pdf", b"chua gan tin")])
        status, data, _ = _http_raw(
            self.rc_port, "POST", "/v1/center/muse-phu/files",
            body=body, headers={
                "Content-Type": ctype,
                "Authorization": "Bearer %s" % PUSH_PHU})
        self.assertEqual(status, 200, data)
        meta = json.loads(data.decode("utf-8"))
        path = "/v1/center/muse-phu/files/%s" % meta["file_id"]
        status, raw, _ = self.gw_get_raw(path, secret=FETCH_PHU)
        self.assertEqual((status, raw), (200, b"chua gan tin"))
        status, _raw, _ = _http_raw(
            self.gw_port, "GET",
            "/v1/center/muse-chinh/files/%s" % meta["file_id"],
            headers={"Authorization": "Bearer %s" % FETCH_CHINH})
        self.assertEqual(status, 404)


# ---------------------------------------------------------------------------
# UI: danh sach phong + chuyen phong + nhap + huy hieu + form theo phong
# ---------------------------------------------------------------------------

class T3cUiFixture(unittest.TestCase):
    """Fixture UI + 3 tai khoan trung tam (2 tham gia, 1 chua)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "config").mkdir()
        (self.root / "secrets").mkdir()
        (self.root / "data" / "bot-a").mkdir(parents=True)
        (self.root / "ui-config").mkdir()
        self.now = time.time()
        (self.root / "registry.json").write_text(json.dumps({
            "version": 1,
            "bots": {"bot-a": {"bot_id": "bot-a", "platform": "zalo",
                               "display_name": "Bot A", "enabled": True,
                               "paused": False,
                               "awaiting_muse_sync": False,
                               "token_pending_verification": False}}}),
            encoding="utf-8")
        self._write_accounts({"muse-chinh": True, "muse-phu": True,
                              "muse-ngoai": False})
        for account_id in ("muse-chinh", "muse-phu"):
            for kind in ("fetch", "push"):
                path = (self.root / "secrets" /
                        ("center-%s.%s_secret" % (account_id, kind)))
                path.write_text("TEST-FAKE-SECRET-%s\n" % kind,
                                encoding="utf-8")
        hashed = ui_auth.hash_password(PASSWORD, n=2 ** 10, r=8, p=1)
        (self.root / "ui-config" / "password.hash").write_text(
            hashed + "\n", encoding="utf-8")
        self.app = ui_app.UiApp(
            self.root,
            unit_runner=lambda a, b: (0, ""),
            unit_status_fn=lambda bot_id: "active",
            tailscale_fn=lambda: {"up": True, "ip": "100.64.0.5"},
            log_fn=lambda bot_id, limit=50: ["log ok"],
            verify_fn=lambda p, u, t: (True, {"id": "1", "name": "Bot"}),
            gateway_status_fn=lambda: "active")
        self.center = center_store.CenterStore(self.root)

    def _write_accounts(self, flags):
        names = {"muse-chinh": "Muse chính", "muse-phu": "Muse phụ",
                 "muse-ngoai": "Muse ngoài"}
        (self.root / "ui-config" / "accounts.json").write_text(
            json.dumps({"version": 1, "accounts": {
                account_id: {
                    "display_name": names[account_id],
                    "center_participating": participating}
                for account_id, participating in flags.items()}}),
            encoding="utf-8")

    # -- request helpers --------------------------------------------------
    def request(self, method, path, form=None, headers=None, query=None,
                raw_body=None):
        body = raw_body if raw_body is not None else b""
        hdrs = dict(headers or {})
        if form is not None:
            body = urlencode(form).encode("utf-8")
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        return ui_app.Request(method, path, query=query or {}, headers=hdrs,
                              body=body, client_ip="127.0.0.1")

    def login(self, password=PASSWORD):
        resp = self.app.handle(self.request("GET", "/login"))
        csrf = re.search(rb'name="login_csrf" value="([^"]+)"',
                         resp.body).group(1).decode()
        cookie = resp.headers["Set-Cookie"].split(";")[0]
        resp = self.app.handle(self.request(
            "POST", "/login",
            form={"password": password, "login_csrf": csrf},
            headers={"Cookie": cookie}))
        self.assertEqual(resp.status, 302, resp.body[:200])
        session_cookie = resp.headers["Set-Cookie"].split(";")[0]
        resp = self.app.handle(self.request(
            "GET", "/", headers={"Cookie": session_cookie}))
        csrf_token = re.search(
            rb'name="csrf_token" value="([^"]+)"',
            resp.body).group(1).decode()
        return session_cookie, csrf_token

    def get(self, path, session_cookie, query=None):
        return self.app.handle(self.request(
            "GET", path, headers={"Cookie": session_cookie},
            query=query or {}))

    def post(self, path, session_cookie, csrf_token, form=None):
        payload = dict(form or {})
        payload["csrf_token"] = csrf_token
        return self.app.handle(self.request(
            "POST", path, form=payload,
            headers={"Cookie": session_cookie}))

    def post_multipart(self, path, session_cookie, csrf_token,
                       fields, files):
        all_fields = list(fields) + [("csrf_token", csrf_token)]
        body, ctype = _build_multipart(all_fields, files)
        return self.app.handle(self.request(
            "POST", path, raw_body=body,
            headers={"Cookie": session_cookie,
                     "Content-Type": ctype}))

    def seed_room_messages(self):
        self.center.append_message("owner", "hoi", None, None,
                                   "chung 1", "m-cccccccc2011")
        self.center.append_message("muse-phu", "hoi", None, None,
                                   "rieng phu", "m-cccccccc2012",
                                   room="dm:muse-phu")

    def make_phu_archived(self):
        """Phu tam ngung (co tat) nhung da co tin trong phong rieng
        -> phong luu tru."""
        self.center.append_message("muse-phu", "hoi", None, None,
                                   "tin truoc khi ngung", "m-cccccccc2021",
                                   room="dm:muse-phu")
        self._write_accounts({"muse-chinh": True, "muse-phu": False,
                              "muse-ngoai": False})


class TestUiRooms(T3cUiFixture):
    def test_room_list_shown(self):
        cookie, _csrf = self.login()
        resp = self.get("/", cookie, query={"tab": ["chat"]})
        self.assertEqual(resp.status, 200)
        body = resp.body.decode("utf-8")
        self.assertIn("Khung chung", body)
        # (L5, nhóm B 21/11 — quyết chủ nhân) Danh sách phòng không
        # còn tiền tố "Riêng:" — phòng riêng chỉ hiện tên tài khoản.
        self.assertIn("Muse phụ", body)
        self.assertNotIn("Riêng: Muse phụ", body)
        self.assertNotIn("dm:muse-ngoai", body)
        self.assertIn('action="/center/room"', body)
        self.assertIn('name="room" value="dm:muse-phu"', body)
        # (v0.6.0, T3i) Danh sach phong o tab Chat; hop chat mang
        # phong dang mo (mac dinh "chung").
        self.assertIn('data-room="chung"', body)
        # Form gui mang truong an room.
        self.assertIn('name="room" value="chung"', body)
        # Tab Trung tam khong con danh sach phong + hop chat.
        resp = self.get("/", cookie, query={"tab": ["center"]})
        self.assertNotIn("Khung chung",
                         resp.body.decode("utf-8"))

    def test_switch_room_post_redirect_and_draft_kept(self):
        cookie, csrf = self.login()
        resp = self.post("/center/room", cookie, csrf, form={
            "room": "dm:muse-phu", "from_room": "chung",
            "draft": "nháp chung", "draft_copied": "1"})
        self.assertEqual(resp.status, 302, resp.body[:200])
        self.assertEqual(
            resp.headers.get("Location"),
            "/?tab=chat&room=dm%3Amuse-phu#center-chat")
        # Nhap phong cu duoc luu.
        self.assertEqual(self.center.get_draft("chung"), "nháp chung")
        # Mo phong phu: hop chat theo phong phu, form mang room phu.
        resp = self.get("/", cookie, query={"tab": ["chat"],
                                        "room": ["dm:muse-phu"]})
        body = resp.body.decode("utf-8")
        self.assertIn('data-room="dm:muse-phu"', body)
        self.assertIn('name="room" value="dm:muse-phu"', body)
        # Quay lai khung chung: nhap hien lai trong textarea.
        resp = self.post("/center/room", cookie, csrf, form={
            "room": "chung", "from_room": "dm:muse-phu",
            "draft": "", "draft_copied": "1"})
        self.assertEqual(resp.status, 302)
        resp = self.get("/", cookie, query={"tab": ["chat"]})
        self.assertIn("nháp chung</textarea>".encode("utf-8"),
                      resp.body)

    def test_switch_room_get_not_allowed(self):
        cookie, _csrf = self.login()
        resp = self.get("/center/room", cookie)
        self.assertEqual(resp.status, 405)

    def test_switch_room_unknown_room_error(self):
        cookie, csrf = self.login()
        resp = self.post("/center/room", cookie, csrf, form={
            "room": "dm:muse-khong-co", "from_room": "chung",
            "draft": "", "draft_copied": "1"})
        self.assertEqual(resp.status, 400)
        self.assertIn("Phòng không tồn tại".encode("utf-8"), resp.body)

    def test_switch_room_no_js_keeps_saved_draft(self):
        # JS tat: truong an draft trong, khong co draft_copied -> GIU
        # NGUYEN ban nhap da luu cua phong cu, khong xoa.
        self.center.save_draft("chung", "nháp cũ")
        cookie, csrf = self.login()
        resp = self.post("/center/room", cookie, csrf, form={
            "room": "dm:muse-phu", "from_room": "chung", "draft": ""})
        self.assertEqual(resp.status, 302)
        self.assertEqual(self.center.get_draft("chung"), "nháp cũ")

    def test_send_message_keeps_room_and_clears_draft(self):
        cookie, csrf = self.login()
        self.center.save_draft("dm:muse-phu", "nháp riêng")
        resp = self.post_multipart(
            "/center/messages", cookie, csrf,
            [("room", "dm:muse-phu"), ("body", "hỏi riêng")], [])
        self.assertEqual(resp.status, 302, resp.body[:200])
        self.assertEqual(
            resp.headers.get("Location"),
            "/?tab=chat&room=dm%3Amuse-phu#center-chat")
        feed, _latest, _floor = self.center.get_feed(
            0, room="dm:muse-phu")
        self.assertEqual(len(feed), 1)
        self.assertEqual(feed[0]["record"]["body"], "hỏi riêng")
        # Gui xong: nhap phong do bi xoa.
        self.assertEqual(self.center.get_draft("dm:muse-phu"), "")

    def test_send_to_archived_room_403(self):
        self.make_phu_archived()
        cookie, csrf = self.login()
        before = len(self.center.read_events())
        resp = self.post_multipart(
            "/center/messages", cookie, csrf,
            [("room", "dm:muse-phu"), ("body", "gui vao luu tru")], [])
        self.assertEqual(resp.status, 403, resp.body[:200])
        self.assertIn("Phòng lưu trữ".encode("utf-8"), resp.body)
        self.assertEqual(len(self.center.read_events()), before)

    def test_send_to_unknown_room_400(self):
        cookie, csrf = self.login()
        resp = self.post_multipart(
            "/center/messages", cookie, csrf,
            [("room", "dm:muse-khong-co"), ("body", "x")], [])
        self.assertEqual(resp.status, 400)
        resp = self.post_multipart(
            "/center/messages", cookie, csrf,
            [("room", "dm:"), ("body", "x")], [])
        self.assertEqual(resp.status, 400)

    def test_archived_room_read_only(self):
        self.make_phu_archived()
        cookie, _csrf = self.login()
        resp = self.get("/", cookie, query={"tab": ["chat"],
                                        "room": ["dm:muse-phu"]})
        self.assertEqual(resp.status, 200)
        body = resp.body.decode("utf-8")
        self.assertIn("Phòng lưu trữ", body)
        self.assertIn("lưu trữ", body)
        # Khong co o nhap chat trong phong luu tru.
        self.assertNotIn('id="center-hoi-body"', body)
        # Tin cu trong phong van xem duoc.
        self.assertIn("tin truoc khi ngung", body)

    def test_unread_badge_counts_and_clears(self):
        # (v0.6.0, T3i — luat da doc moi) Mo fragment KHONG tu danh
        # dau da doc; chi POST /center/mark-read (bam vien) moi
        # danh dau.
        self.center.append_message("muse-phu", "hoi", None, None,
                                   "tin phu 1", "m-cccccccc2031",
                                   room="dm:muse-phu")
        self.center.append_message("muse-phu", "hoi", None, None,
                                   "tin phu 2", "m-cccccccc2032",
                                   room="dm:muse-phu")
        cookie, _csrf = self.login()
        resp = self.get("/", cookie, query={"tab": ["chat"]})
        self.assertIn(b'<span class="badge" data-chat-unread-badge>'
                      b'2</span>', resp.body)
        # Mo fragment phong phu 3 lan (polling) -> huy hieu van 2.
        for _ in range(3):
            resp = self.get("/fragments/center-chat", cookie, query={
                "room": ["dm:muse-phu"], "chat_limit": ["50"]})
            self.assertEqual(resp.status, 200)
        resp = self.get("/", cookie, query={"tab": ["chat"]})
        self.assertIn(b'<span class="badge" data-chat-unread-badge>'
                      b'2</span>', resp.body)
        # Bam vien (POST mark-read) -> huy hieu ve 0.
        cookie, csrf = self.login()
        resp = self.post("/center/mark-read", cookie, csrf, {
            "room": "dm:muse-phu", "seq": "2"})
        self.assertEqual(resp.status, 200)
        self.assertIn(b'"ok": true', resp.body)
        resp = self.get("/", cookie, query={"tab": ["chat"]})
        self.assertNotIn(b'data-chat-unread-badge>0<', resp.body)
        self.assertNotIn(b'data-chat-unread-badge>2<', resp.body)

    def test_owner_messages_do_not_create_badge(self):
        self.center.append_message("owner", "hoi", None, None,
                                   "tin chu nhan", "m-cccccccc2041",
                                   room="dm:muse-phu")
        cookie, _csrf = self.login()
        resp = self.get("/", cookie, query={"tab": ["center"]})
        self.assertNotIn(b'class="room-badge"', resp.body)

    def test_fragment_by_room(self):
        self.seed_room_messages()
        cookie, _csrf = self.login()
        resp = self.get("/fragments/center-chat", cookie, query={
            "room": ["chung"], "chat_limit": ["50"]})
        self.assertEqual(resp.status, 200)
        body = resp.body.decode("utf-8")
        self.assertIn("chung 1", body)
        self.assertNotIn("rieng phu", body)
        resp = self.get("/fragments/center-chat", cookie, query={
            "room": ["dm:muse-phu"], "chat_limit": ["50"]})
        body = resp.body.decode("utf-8")
        self.assertIn("rieng phu", body)
        self.assertNotIn("chung 1", body)

    def test_see_more_keeps_room(self):
        # (v0.6.0, T3i) Khong con nut "Xem them": fragment mang the
        # meta (has-more + oldest-seq) de JS tai 50 tin cu qua
        # before_seq, giu nguyen phong.
        for i in range(55):
            self.center.append_message(
                "muse-phu", "hoi", None, None, "tin %02d" % i,
                "m-cccccccccc%02d" % i, room="dm:muse-phu")
        cookie, _csrf = self.login()
        resp = self.get("/fragments/center-chat", cookie, query={
            "room": ["dm:muse-phu"], "chat_limit": ["50"]})
        body = resp.body.decode("utf-8")
        self.assertNotIn("Xem thêm tin cũ", body)
        self.assertIn('data-has-more="true"', body)
        self.assertIn('data-oldest-seq="6"', body)
        self.assertIn("tin 54", body)
        self.assertNotIn("tin 04", body)
        # Tai tin cu qua before_seq: lay 50 tin lien truoc seq 6.
        resp = self.get("/fragments/center-chat", cookie, query={
            "room": ["dm:muse-phu"], "before_seq": ["6"]})
        body = resp.body.decode("utf-8")
        self.assertIn("tin 00", body)
        self.assertIn("tin 04", body)
        self.assertNotIn("tin 05", body)
        self.assertIn('data-has-more="false"', body)

    def test_form_no_longer_has_room_note_about_losing_file(self):
        cookie, _csrf = self.login()
        resp = self.get("/", cookie, query={"tab": ["chat"]})
        self.assertNotIn(
            "Đổi phòng sẽ mất file đã chọn, chỉ giữ lại chữ đã gõ."
            .encode("utf-8"), resp.body)


class TestUiChatCssJsRooms(T3cUiFixture):
    def test_room_css_and_js(self):
        self.assertIn(".room-row", APP_CSS)
        self.assertIn(".room-badge", APP_CSS)
        self.assertIn("#421d24", APP_CSS)  # nen do ruou cua huy hieu
        self.assertIn("draft_copied", APP_JS)
        self.assertIn("center-hoi-body", APP_JS)
        # Khong them framework JS moi.
        self.assertNotIn("<script", APP_JS)


# ---------------------------------------------------------------------------
# Phia Muse: outbox gui room theo phong
# ---------------------------------------------------------------------------

def _build_muse_pc_root(tmp):
    root = Path(tmp)
    (root / "secrets").mkdir(parents=True)
    (root / "ui-config").mkdir(parents=True)
    (root / "data" / "bot-a").mkdir(parents=True)
    _write_json(root / "registry.json", {
        "version": 1,
        "bots": {"bot-a": {"bot_id": "bot-a", "platform": "zalo"}}})
    (root / "secrets" / "bot-a.queue_secret").write_text(
        "TEST-FAKE-QUEUE-BOT-A\n")
    _write_json(root / "data" / "bot-a" / "state.json", {
        "bot_id": "bot-a", "queue_latest_seq": 0, "queue_floor_seq": 0})
    (root / "data" / "bot-a" / "queue.jsonl").write_text("",
                                                        encoding="utf-8")
    _write_json(root / "ui-config" / "accounts.json", {
        "accounts": {
            "muse-chinh": {"display_name": "Muse chinh",
                           "center_participating": True},
            "muse-phu": {"display_name": "Muse phu",
                         "center_participating": True},
        }})
    for name, value in (
            ("center-muse-chinh.fetch_secret", FETCH_CHINH),
            ("center-muse-chinh.push_secret", PUSH_CHINH),
            ("center-muse-phu.fetch_secret", FETCH_PHU),
            ("center-muse-phu.push_secret", PUSH_PHU)):
        (root / "secrets" / name).write_text(value + "\n")
    return root


class T3cMuseFixture(unittest.TestCase):
    """Hub that (gateway + receiver) + thu muc goc Muse tam."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="center-t3c-")
        self.addCleanup(self.tmp.cleanup)
        self.pc_root = _build_muse_pc_root(Path(self.tmp.name) / "pc")
        self.muse_root = Path(self.tmp.name) / "muse"
        self.muse_root.mkdir()
        self.logs = []
        self.networks = [ipaddress.ip_network("127.0.0.0/8"),
                         ipaddress.ip_network("::1/128")]
        self.gw_ctx = gateway.GatewayContext(
            self.pc_root, self.networks, log_fn=lambda msg: None)
        self.gw_server, self.gw_port, self.gw_thread = _serve(
            lambda: gateway.make_server(self.gw_ctx, "127.0.0.1", 0))
        self.addCleanup(_stop, self.gw_server, self.gw_thread)
        self.rc_ctx = receiver.ReceiverContext(
            self.pc_root, self.networks, log_fn=lambda msg: None, min_gap=0)
        self.rc_server, self.rc_port, self.rc_thread = _serve(
            lambda: receiver.make_server(self.rc_ctx, "127.0.0.1", 0))
        self.addCleanup(_stop, self.rc_server, self.rc_thread)
        self.gw_base = "http://127.0.0.1:%d" % self.gw_port
        self.rc_base = "http://127.0.0.1:%d" % self.rc_port
        self._write_center_config("muse-phu", FETCH_PHU, PUSH_PHU)

    def _write_center_config(self, account_id, fetch_secret, push_secret):
        _write_json(self.muse_root / "center-config"
                    / ("%s.json" % account_id), {
                        "endpoint": self.gw_base,
                        "receiver_endpoint": self.rc_base,
                        "fetch_secret": fetch_secret,
                        "push_secret": push_secret,
                        "via_proxy": False,
                    })


class TestOutboxRoom(T3cMuseFixture):
    def test_enqueue_message_room_ok(self):
        row = center_outbox.enqueue_message(
            self.muse_root, "muse-phu", "hoi", "tra loi rieng",
            room="dm:muse-phu")
        self.assertEqual(row["room"], "dm:muse-phu")
        # Khong truyen room -> None (hub mac dinh "chung").
        row2 = center_outbox.enqueue_message(
            self.muse_root, "muse-phu", "hoi", "tra loi chung")
        self.assertIsNone(row2["room"])

    def test_enqueue_message_bad_room(self):
        for bad in ("dm:", "DM:muse-phu", "chungx", "dm:muse phu"):
            with self.assertRaises(ValueError, msg=bad):
                center_outbox.enqueue_message(
                    self.muse_root, "muse-phu", "hoi", "x", room=bad)

    def test_enqueue_bao_cao_room_rejected(self):
        # bao-cao LUON o khung chung (P5).
        with self.assertRaises(ValueError):
            center_outbox.enqueue_message(
                self.muse_root, "muse-phu", "bao-cao", "x",
                room="dm:muse-phu")

    def test_post_row_includes_room(self):
        captured = {}

        def fake_http(url, secret, payload, timeout, label):
            captured.update(payload)
            return 200, {"duplicate": False}, None

        config = {"account_id": "muse-phu",
                  "receiver_endpoint": self.rc_base,
                  "push_secret": PUSH_PHU}
        row = {"kind": "hoi", "msg_id": "m-cccccccc3011",
               "to_account": None, "task_id": None, "body": "tra loi",
               "file_id": None, "room": "dm:muse-phu"}
        status, body, error, _retry_after = center_outbox._post_row(
            None, config, row, fake_http)
        self.assertEqual(status, 200)
        self.assertEqual(captured["room"], "dm:muse-phu")
        # Tin khong room: khong gui khoa room.
        captured.clear()
        row2 = dict(row, room=None)
        center_outbox._post_row(None, config, row2, fake_http)
        self.assertNotIn("room", captured)
        # KHONG bao gio gui mentions trong body (may chu tu tach).
        self.assertNotIn("mentions", captured)

    def test_cli_room_message(self):
        body_file = self.muse_root / "body.txt"
        body_file.write_text("tra loi rieng", encoding="utf-8")
        code = center_outbox.main([
            "--root", str(self.muse_root), "--account-id", "muse-phu",
            "--task-id", "t-t3c-0001", "--message-kind", "hoi",
            "--body-file", str(body_file), "--room", "dm:muse-phu"])
        self.assertEqual(code, 0)
        rows, _total, _skipped = center_outbox.read_outbox(self.muse_root)
        self.assertEqual(rows[0][1]["room"], "dm:muse-phu")
        self.assertEqual(rows[0][1]["body"], "tra loi rieng")

    def test_end_to_end_room_message(self):
        # Worker tra loi tin trong phong rieng -> tin ghi dung phong.
        row = center_outbox.enqueue_message(
            self.muse_root, "muse-phu", "hoi", "tra loi rieng",
            room="dm:muse-phu")
        self.assertEqual(row["room"], "dm:muse-phu")
        result = center_outbox.flush(self.muse_root,
                                     account_id="muse-phu")
        self.assertEqual(result["sent"], 1, result)
        fetched = center_fetcher.run_cycle(
            self.muse_root, log_fn=self.logs.append,
            alert_fn=lambda k, a, d: None)
        self.assertFalse(fetched["skipped"])
        messages, _ = center_fetcher.read_jsonl(
            self.muse_root / "center_messages.jsonl")
        self.assertEqual(len(messages), 1)
        record = messages[0]["record"]
        self.assertEqual(record["room"], "dm:muse-phu")
        self.assertEqual(record["schema_version"], 3)


if __name__ == "__main__":
    unittest.main()
