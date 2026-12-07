#!/usr/bin/env python3
"""Test dot T3b (v0.2.5): chat trung tam kieu Telegram + gui file +
tu cuon + sua nho tab Trung tam.

unittest, stdlib-only, HTTP that tren localhost (gateway + receiver
that trong tien trinh). Moi gia tri secret trong test deu la mau gia
dang ro rang ("TEST-FAKE-..."), khong secret that, khong noi dung
tin that. File dinh kem trong test chi la bytes gia.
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
from unittest import mock
from urllib.parse import urlencode

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "muse-side"))
sys.path.insert(0, str(REPO_ROOT))

import center_fetcher  # noqa: E402
import center_files  # noqa: E402
import center_outbox  # noqa: E402
from pc.center import center_store  # noqa: E402
from pc.gateway import gateway_main as gateway  # noqa: E402
from pc.sync_receiver import receiver_main as receiver  # noqa: E402
from pc.ui import ui_app, ui_auth, ui_pages  # noqa: E402
from pc.ui.ui_static import APP_CSS, APP_JS  # noqa: E402
from shared import multipart  # noqa: E402

FETCH_CHINH = "TEST-FAKE-CENTER-FETCH-CHINH"
PUSH_CHINH = "TEST-FAKE-CENTER-PUSH-CHINH"
FETCH_PHU = "TEST-FAKE-CENTER-FETCH-PHU"
PUSH_PHU = "TEST-FAKE-CENTER-PUSH-PHU"
FETCH_NGOAI = "TEST-FAKE-CENTER-FETCH-NGOAI"
PUSH_NGOAI = "TEST-FAKE-CENTER-PUSH-NGOAI"
DUE = "2026-11-25T10:00:00+07:00"
PASSWORD = "mat-khau-dai-123"


def _build_multipart(fields, files, boundary="----TESTB"):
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


# ---------------------------------------------------------------------------
# Store: kho file + tin kem file (schema v2)
# ---------------------------------------------------------------------------

class TestStoreFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = center_store.CenterStore(self.tmp.name)

    def test_save_file_ok_meta_and_modes(self):
        data = b"ket qua nghien cuu"
        meta = self.store.save_file("muse-phu", "ket-qua.pdf", data)
        self.assertRegex(meta["file_id"], r"^f-[0-9a-f]{12}$")
        self.assertEqual(meta["file_name"], "ket-qua.pdf")
        self.assertEqual(meta["file_size"], len(data))
        self.assertEqual(meta["sha256"],
                         hashlib.sha256(data).hexdigest())
        self.assertEqual(meta["uploaded_by"], "muse-phu")
        files_dir = Path(self.tmp.name) / "data" / "center" / "files"
        self.assertEqual(files_dir.stat().st_mode & 0o777, 0o700)
        target = files_dir / meta["file_id"]
        self.assertEqual(target.read_bytes(), data)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        sidecar = files_dir / (meta["file_id"] + ".meta.json")
        self.assertEqual(sidecar.stat().st_mode & 0o777, 0o600)
        # Ten goc KHONG thanh duong dan: khong co file ten goc.
        self.assertFalse((files_dir / "ket-qua.pdf").exists())
        self.assertEqual(self.store.get_file_meta(meta["file_id"]),
                         meta)

    def test_save_file_errors(self):
        with self.assertRaises(center_store.CenterError) as cm:
            self.store.save_file("muse-phu", "rong.bin", b"")
        self.assertEqual((cm.exception.http_status, cm.exception.error),
                         (400, "empty_file"))
        with self.assertRaises(center_store.CenterError) as cm:
            self.store.save_file("muse-phu", "x" * 201 + ".bin", b"x")
        self.assertEqual(cm.exception.error, "bad_file_name")
        with self.assertRaises(center_store.CenterError) as cm:
            self.store.save_file("muse-phu", "ten\nxuong-dong.bin", b"x")
        self.assertEqual(cm.exception.error, "bad_file_name")
        with self.assertRaises(center_store.CenterError) as cm:
            self.store.save_file("muse-phu",
                                 "queue_secret: TEST-FAKE-XYZ", b"x")
        self.assertEqual((cm.exception.http_status, cm.exception.error),
                         (400, "blocked_secret_pattern"))

    def test_save_file_too_large(self):
        big = b"x" * (center_store.MAX_FILE_BYTES + 1)
        with self.assertRaises(center_store.CenterError) as cm:
            self.store.save_file("muse-phu", "lon.bin", big)
        self.assertEqual((cm.exception.http_status, cm.exception.error),
                         (413, "file_too_large"))
        # Qua 50 MB: khong luu gi.
        self.assertEqual(list(
            (Path(self.tmp.name) / "data" / "center" / "files").glob(
                "f-*")) if (Path(self.tmp.name) / "data" / "center"
                            / "files").exists() else [], [])

    def test_file_limits_are_200mb_and_4gb(self):
        # Khoa gioi han: 200 MB/file + kho 4 GB (chu nhan duyet
        # 02/12/2026, thay muc 50 MB + 2 GB quyet 20/11).
        self.assertEqual(center_store.MAX_FILE_BYTES, 200 * 1024 * 1024)
        self.assertEqual(center_store.MAX_FILE_STORE_BYTES,
                         4 * 1024 * 1024 * 1024)

    def test_save_file_exactly_50mb_ok(self):
        # Bien: dung 50 MB thi qua (chi hon 50 MB moi bi tu choi).
        data = b"x" * center_store.MAX_FILE_BYTES
        meta = self.store.save_file("muse-phu", "dung-50mb.bin", data)
        self.assertEqual(meta["file_size"], center_store.MAX_FILE_BYTES)

    def test_save_file_store_full_retryable(self):
        with mock.patch.object(center_store, "MAX_FILE_STORE_BYTES",
                               100):
            self.store.save_file("muse-phu", "a.bin", b"x" * 60)
            with self.assertRaises(center_store.CenterError) as cm:
                self.store.save_file("muse-phu", "b.bin", b"y" * 60)
            self.assertEqual(
                (cm.exception.http_status, cm.exception.error),
                (413, "store_full"))

    def test_append_message_with_file_schema_v2(self):
        meta = self.store.save_file("muse-phu", "ket-qua.pdf", b"data")
        msg, dup = self.store.append_message(
            "muse-phu", "bao-cao", None, None, "", "m-aaaaaaaaaa01",
            file_id=meta["file_id"])
        self.assertFalse(dup)
        self.assertEqual(msg["schema_version"], 2)
        self.assertEqual(msg["file"]["file_id"], meta["file_id"])
        self.assertEqual(msg["file"]["file_name"], "ket-qua.pdf")
        # Tin text thuong van schema v1, khong khoa file.
        msg2, _ = self.store.append_message(
            "muse-phu", "hoi", None, None, "Xin chao", "m-aaaaaaaaaa02")
        self.assertEqual(msg2["schema_version"], 1)
        self.assertIsNone(msg2["file"])

    def test_append_message_file_errors(self):
        meta = self.store.save_file("muse-phu", "ket-qua.pdf", b"data")
        # File cua tai khoan khac -> 400 unknown_file_id.
        with self.assertRaises(center_store.CenterError) as cm:
            self.store.append_message(
                "muse-chinh", "hoi", None, None, "x", "m-aaaaaaaaaa03",
                file_id=meta["file_id"])
        self.assertEqual(cm.exception.error, "unknown_file_id")
        # File khong ton tai -> 400.
        with self.assertRaises(center_store.CenterError) as cm:
            self.store.append_message(
                "muse-phu", "hoi", None, None, "x", "m-aaaaaaaaaa04",
                file_id="f-000000000000")
        self.assertEqual(cm.exception.error, "unknown_file_id")
        # Vua khong body vua khong file -> 400.
        with self.assertRaises(center_store.CenterError) as cm:
            self.store.append_message(
                "muse-phu", "hoi", None, None, "", "m-aaaaaaaaaa05")
        self.assertEqual(cm.exception.error, "bad_body")
        # giao-viec kem file van bi cam (F18).
        with self.assertRaises(center_store.CenterError) as cm:
            self.store.append_message(
                "muse-phu", "giao-viec", None, None, "x",
                "m-aaaaaaaaaa06", file_id=meta["file_id"])
        self.assertEqual(cm.exception.error, "kind_not_allowed")

    def test_prune_deletes_file_of_pruned_message_only(self):
        meta1 = self.store.save_file("muse-phu", "mot.pdf", b"111")
        meta2 = self.store.save_file("muse-phu", "hai.pdf", b"222")
        # Cung file gan 2 tin: tin cu bi prune, tin moi giu lai.
        self.store.append_message("muse-phu", "hoi", None, None, "a",
                                  "m-aaaaaaaaaa11",
                                  file_id=meta1["file_id"])
        self.store.append_message("muse-phu", "hoi", None, None, "b",
                                  "m-aaaaaaaaaa12",
                                  file_id=meta1["file_id"])
        self.store.append_message("muse-phu", "hoi", None, None, "c",
                                  "m-aaaaaaaaaa13",
                                  file_id=meta2["file_id"])
        stats = self.store.prune(max_events=2, cursors={"muse-phu": 3})
        self.assertEqual(stats["cut"], 1)
        self.assertEqual(stats["files_deleted"], 0)  # file1 con tin giu
        self.assertIsNotNone(self.store.get_file_meta(meta1["file_id"]))
        # Cat them 1 tin nua: file1 het tin tham chieu -> bi xoa.
        stats = self.store.prune(max_events=1, cursors={"muse-phu": 3})
        self.assertEqual(stats["cut"], 1)
        self.assertEqual(stats["files_deleted"], 1)
        self.assertIsNone(self.store.get_file_meta(meta1["file_id"]))
        self.assertIsNotNone(self.store.get_file_meta(meta2["file_id"]))

    def test_prune_files_unreferenced_old_only(self):
        meta_old = self.store.save_file("muse-phu", "cu.pdf", b"old")
        meta_new = self.store.save_file("muse-phu", "moi.pdf", b"new")
        # Gia tuoi sidecar file cu: 8 ngay truoc.
        sidecar = (Path(self.tmp.name) / "data" / "center" / "files"
                   / (meta_old["file_id"] + ".meta.json"))
        data = json.loads(sidecar.read_text(encoding="utf-8"))
        data["uploaded_at"] = "2026-11-11T00:00:00+00:00"
        sidecar.write_text(json.dumps(data), encoding="utf-8")
        stats = self.store.prune_files(
            now=center_store.datetime(2026, 11, 19, 12, 0, 0,
                                      tzinfo=center_store.timezone.utc))
        self.assertEqual(stats["deleted"], 1)
        self.assertEqual(stats["kept"], 1)
        self.assertIsNone(self.store.get_file_meta(meta_old["file_id"]))
        self.assertIsNotNone(self.store.get_file_meta(meta_new["file_id"]))
        # File do (chi bytes, chua sidecar) coi nhu khong ton tai.
        orphan = self.store.file_bytes_path("f-1234567890ab")
        orphan.parent.mkdir(parents=True, exist_ok=True)
        orphan.write_bytes(b"do")
        self.assertIsNone(self.store.get_file_meta("f-1234567890ab"))

    def test_attachment_disposition(self):
        disp = center_store.attachment_disposition('bao cao "2026".pdf')
        self.assertTrue(disp.startswith("attachment;"))
        self.assertIn('filename*=UTF-8\'\'', disp)
        self.assertNotIn("\n", disp)
        self.assertNotIn("\r", disp)


class TestMultipartParser(unittest.TestCase):
    def test_round_trip_fields_and_binary_file(self):
        body, ctype = _build_multipart(
            [("csrf_token", "abc"), ("body", "xin chào")],
            [("file", "ket qua.pdf", b"\x00\x01\xffPDF")])
        fields, files = multipart.parse_multipart(body, ctype)
        self.assertEqual(fields["csrf_token"], ["abc"])
        self.assertEqual(fields["body"], ["xin chào"])
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0]["filename"], "ket qua.pdf")
        self.assertEqual(files[0]["data"], b"\x00\x01\xffPDF")

    def test_missing_boundary_and_bad_part(self):
        with self.assertRaises(ValueError):
            multipart.parse_multipart(b"--x\r\n", "multipart/form-data")
        with self.assertRaises(ValueError):
            multipart.parse_multipart(
                b"--B\r\nkhong-co-header\r\n\r\nx\r\n--B--\r\n",
                "multipart/form-data; boundary=B")


# ---------------------------------------------------------------------------
# HTTP: receiver POST /files + gateway GET /files/<id>
# ---------------------------------------------------------------------------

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


class T3bHttpFixture(unittest.TestCase):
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

    def gw_get_raw(self, path, secret=FETCH_PHU):
        headers = {}
        if secret is not None:
            headers["Authorization"] = "Bearer %s" % secret
        return _http_raw(self.gw_port, "GET", path, headers=headers)

    def rc_upload(self, account, file_name, data, secret=PUSH_PHU,
                  field="file"):
        body, ctype = _build_multipart(
            [], [(field, file_name, data)])
        return self._rc_upload_raw(account, body, ctype, secret)

    def _rc_upload_raw(self, account, body, ctype, secret):
        headers = {"Content-Type": ctype}
        if secret is not None:
            headers["Authorization"] = "Bearer %s" % secret
        status, data, resp_headers = _http_raw(
            self.rc_port, "POST", "/v1/center/%s/files" % account,
            body=body, headers=headers)
        try:
            parsed = json.loads(data.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            parsed = {"raw": data}
        return status, parsed, resp_headers

    def rc_post_json(self, path, payload, secret=PUSH_CHINH):
        return _http_json(self.rc_port, "POST", path, payload=payload,
                          secret=secret)

    def upload_ok(self, account="muse-phu", file_name="ket-qua.pdf",
                  data=b"noi dung file", secret=PUSH_PHU):
        status, body, _ = self.rc_upload(account, file_name, data,
                                         secret=secret)
        self.assertEqual(status, 200, body)
        self.assertRegex(body["file_id"], r"^f-[0-9a-f]{12}$")
        self.assertEqual(body["file_name"], file_name)
        self.assertEqual(body["file_size"], len(data))
        self.assertEqual(body["sha256"],
                         hashlib.sha256(data).hexdigest())
        return body


class TestReceiverFiles(T3bHttpFixture):
    def test_upload_ok_and_message_with_file(self):
        meta = self.upload_ok()
        # Tin kem file: body rong van duoc.
        status, body, _ = self.rc_post_json(
            "/v1/center/muse-phu/messages",
            {"msg_id": "m-aaaaaaaaaa21", "kind": "bao-cao",
             "to_account": None, "task_id": None, "body": "",
             "file_id": meta["file_id"]}, secret=PUSH_PHU)
        self.assertEqual(status, 200, body)
        self.assertFalse(body["duplicate"])
        # Feed tra tin kem metadata file (khong base64).
        status, body, _ = _http_json(
            self.gw_port, "GET",
            "/v1/center/muse-phu/feed?since=0", secret=FETCH_PHU)
        self.assertEqual(status, 200)
        messages = [e for e in body["events"]
                    if e.get("kind") == "message"]
        self.assertEqual(len(messages), 1)
        record = messages[0]["record"]
        self.assertEqual(record["schema_version"], 2)
        self.assertEqual(record["file"]["file_id"], meta["file_id"])
        self.assertNotIn("base64", json.dumps(record))

    def test_upload_auth_matrix(self):
        status, body, _ = self.rc_upload("muse-phu", "a.pdf", b"x",
                                         secret="TEST-FAKE-WRONG")
        self.assertEqual((status, body.get("error")), (401, "unauthorized"))
        status, body, _ = self.rc_upload("muse-phu", "a.pdf", b"x",
                                         secret=None)
        self.assertEqual(status, 401)
        status, body, _ = self.rc_upload("khong-co", "a.pdf", b"x",
                                         secret=PUSH_PHU)
        self.assertEqual(status, 404)
        # Chua tham gia (co secret, co tat) -> 403 not_participating.
        status, body, _ = self.rc_upload("muse-ngoai", "a.pdf", b"x",
                                         secret=PUSH_NGOAI)
        self.assertEqual((status, body.get("error")),
                         (403, "not_participating"))

    def test_upload_bad_requests(self):
        # File rong -> 400 empty_file.
        status, body, _ = self.rc_upload("muse-phu", "rong.bin", b"")
        self.assertEqual((status, body.get("error")),
                         (400, "empty_file"))
        # Sai truong file -> 400.
        status, body, _ = self.rc_upload("muse-phu", "a.pdf", b"x",
                                         field="anh")
        self.assertEqual(status, 400)
        # 2 file 1 lan -> 400.
        multipart_body, ctype = _build_multipart(
            [], [("file", "a.pdf", b"x"), ("file", "b.pdf", b"y")])
        headers = {"Content-Type": ctype,
                   "Authorization": "Bearer %s" % PUSH_PHU}
        status, data, _ = _http_raw(
            self.rc_port, "POST", "/v1/center/muse-phu/files",
            body=multipart_body, headers=headers)
        self.assertEqual(status, 400)
        # Ten file khop mau R6 -> 400.
        status, body, _ = self.rc_upload(
            "muse-phu", "queue_secret: TEST-FAKE-XYZ", b"x")
        self.assertEqual((status, body.get("error")),
                         (400, "blocked_secret_pattern"))
        # Ten file > 200 ky tu -> 400.
        status, body, _ = self.rc_upload(
            "muse-phu", "x" * 201 + ".pdf", b"x")
        self.assertEqual(status, 400)

    def test_upload_too_large_413(self):
        big = b"x" * (center_store.MAX_FILE_BYTES + 1)
        status, body, _ = self.rc_upload("muse-phu", "lon.bin", big)
        self.assertEqual((status, body.get("error")),
                         (413, "file_too_large"))
        # Qua 50 MB: khong luu gi.
        files_dir = self.root / "data" / "center" / "files"
        self.assertFalse(files_dir.exists()
                         and any(files_dir.iterdir()))

    def test_upload_store_full_413_retryable(self):
        with mock.patch.object(center_store, "MAX_FILE_STORE_BYTES",
                               100):
            self.upload_ok(data=b"x" * 60)
            status, body, _ = self.rc_upload("muse-phu", "b.bin",
                                             b"y" * 60)
            self.assertEqual((status, body.get("error")),
                             (413, "store_full"))

    def test_message_unknown_file_id_two_cases(self):
        meta_phu = self.upload_ok(file_name="cua-phu.pdf")
        meta_chinh = self.upload_ok(account="muse-chinh",
                                    file_name="cua-chinh.pdf",
                                    secret=PUSH_CHINH)
        # (a) Lan dau bi 400 -> duoc gui lai cung msg_id voi file_id
        # da sua (tin chua tung duoc ghi).
        status, body, _ = self.rc_post_json(
            "/v1/center/muse-phu/messages",
            {"msg_id": "m-aaaaaaaaaa22", "kind": "hoi",
             "to_account": None, "task_id": None, "body": "hoi",
             "file_id": meta_chinh["file_id"]}, secret=PUSH_PHU)
        self.assertEqual((status, body.get("error")),
                         (400, "unknown_file_id"))
        status, body, _ = self.rc_post_json(
            "/v1/center/muse-phu/messages",
            {"msg_id": "m-aaaaaaaaaa22", "kind": "hoi",
             "to_account": None, "task_id": None, "body": "hoi",
             "file_id": meta_phu["file_id"]}, secret=PUSH_PHU)
        self.assertEqual(status, 200, body)
        self.assertFalse(body["duplicate"])
        # (b) Lan dau da thanh cong -> gui lai cung msg_id voi noi
        # dung khac thi dedupe tra ban da luu, khong ghi them.
        status, body, _ = self.rc_post_json(
            "/v1/center/muse-phu/messages",
            {"msg_id": "m-aaaaaaaaaa22", "kind": "hoi",
             "to_account": None, "task_id": None,
             "body": "noi dung khac", "file_id": meta_phu["file_id"]},
            secret=PUSH_PHU)
        self.assertEqual(status, 200)
        self.assertTrue(body["duplicate"])
        status, feed, _ = _http_json(
            self.gw_port, "GET",
            "/v1/center/muse-phu/feed?since=0", secret=FETCH_PHU)
        messages = [e for e in feed["events"]
                    if e.get("kind") == "message"]
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["record"]["body"], "hoi")

    def test_message_giao_viec_with_file_rejected(self):
        meta = self.upload_ok()
        status, body, _ = self.rc_post_json(
            "/v1/center/muse-phu/messages",
            {"msg_id": "m-aaaaaaaaaa23", "kind": "giao-viec",
             "to_account": None, "task_id": None, "body": "x",
             "file_id": meta["file_id"]}, secret=PUSH_PHU)
        self.assertEqual((status, body.get("error")),
                         (400, "kind_not_allowed"))


class TestGatewayFiles(T3bHttpFixture):
    def test_download_ok_headers_and_bytes(self):
        data = b"<html><script>alert(1)</script></html>"
        meta = self.upload_ok(file_name="trang.html", data=data)
        status, raw, headers = self.gw_get_raw(
            "/v1/center/muse-phu/files/%s" % meta["file_id"])
        self.assertEqual(status, 200)
        self.assertEqual(raw, data)
        # File HTML tai ve dang octet-stream + attachment (khong mo
        # inline, khong chay script).
        self.assertEqual(headers.get("Content-Type"),
                         "application/octet-stream")
        self.assertIn("attachment",
                      headers.get("Content-Disposition", ""))
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")

    def test_download_auth_matrix(self):
        meta = self.upload_ok()
        path = "/v1/center/muse-phu/files/%s" % meta["file_id"]
        status, _, _ = self.gw_get_raw(path, secret="TEST-FAKE-WRONG")
        self.assertEqual(status, 401)
        status, _, _ = self.gw_get_raw(path, secret=None)
        self.assertEqual(status, 401)
        status, _, _ = self.gw_get_raw(
            "/v1/center/khong-co/files/%s" % meta["file_id"])
        self.assertEqual(status, 404)
        # Chua tham gia -> 403 (thu tu 404 -> 401 -> 403).
        status, _, _ = self.gw_get_raw(
            "/v1/center/muse-ngoai/files/%s" % meta["file_id"],
            secret=FETCH_NGOAI)
        self.assertEqual(status, 403)
        # File khong ton tai / sai mau -> 404 chung.
        status, _, _ = self.gw_get_raw(
            "/v1/center/muse-phu/files/f-000000000000")
        self.assertEqual(status, 404)
        status, _, _ = self.gw_get_raw(
            "/v1/center/muse-phu/files/khong-dung-mau")
        self.assertEqual(status, 404)

    def test_download_after_delete_404(self):
        meta = self.upload_ok()
        store = center_store.CenterStore(self.root)
        self.assertTrue(store.delete_file(meta["file_id"]))
        status, _, _ = self.gw_get_raw(
            "/v1/center/muse-phu/files/%s" % meta["file_id"])
        self.assertEqual(status, 404)


# ---------------------------------------------------------------------------
# UI: khung chat kieu Telegram + form multipart + nut tai khoan + nhan nut ma
# ---------------------------------------------------------------------------

class T3bUiFixture(unittest.TestCase):
    """Fixture UI + 3 tai khoan trung tam (2 co secret, 1 chua)."""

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
        (self.root / "ui-config" / "accounts.json").write_text(
            json.dumps({"version": 1, "accounts": {
                "muse-chinh": {"display_name": "Muse chính",
                               "center_participating": True},
                "muse-phu": {"display_name": "Muse phụ",
                             "center_participating": True},
                "muse-ngoai": {"display_name": "Muse ngoài",
                               "center_participating": False},
            }}), encoding="utf-8")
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

    def post_multipart_no_csrf(self, path, session_cookie, fields, files):
        body, ctype = _build_multipart(list(fields), files)
        return self.app.handle(self.request(
            "POST", path, raw_body=body,
            headers={"Cookie": session_cookie,
                     "Content-Type": ctype}))

    def create_task(self, assigned_to="muse-phu", title="Việc thử"):
        due = time.strftime("%Y-%m-%dT%H:%M:%S+07:00",
                            time.localtime(self.now + 86400))
        task, _dup = self.center.create_task(
            "owner", title, "Nội dung việc thử", "nghien-cuu",
            assigned_to, due, "key-%s" % title)
        return task["task_id"]

    def seed_message(self, from_account, kind, body, task_id=None,
                     file_id=None, msg_id=None):
        if msg_id is None:
            self._msg_seq = getattr(self, "_msg_seq", 0) + 1
            msg_id = "m-%012d" % self._msg_seq
        msg, _ = self.center.append_message(
            from_account, kind, None, task_id, body,
            msg_id, file_id=file_id)
        return msg

    def audit_entries(self):
        path = self.root / "ui-config" / "audit.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in
                path.read_text(encoding="utf-8").splitlines() if line.strip()]


class TestUiChatBubbles(T3bUiFixture):
    def test_bubbles_sides_names_kinds_task_title(self):
        task_id = self.create_task(title="Kiểm tra báo cáo tháng 10")
        self.seed_message("owner", "hoi", "Cho hỏi tiến độ",
                          task_id=task_id)
        meta = self.center.save_file("muse-phu", "ket-qua.pdf",
                                     b"noi dung")
        self.seed_message("muse-phu", "bao-cao", "Xong rồi",
                          task_id=task_id, file_id=meta["file_id"])
        session_cookie, _ = self.login()
        # (v0.6.0, T3i) Bong bong o tab Chat rieng (khong con o tab
        # Trung tam).
        html = self.get("/", session_cookie,
                        query={"tab": ["chat"]}).body.decode()
        # Bong bóng 2 bên + tên + chip loại + TÊN VIỆC (không phải id).
        self.assertIn('class="msg msg--owner"', html)
        self.assertIn('class="msg msg--account"', html)
        self.assertIn("Chủ nhân", html)
        self.assertIn("Muse phụ", html)
        self.assertIn("Hỏi", html)
        self.assertIn("Báo cáo", html)
        self.assertIn("Kiểm tra báo cáo tháng 10", html)
        # Chip file: tên + dung lượng + link tải về, KHÔNG <img>.
        self.assertIn("ket-qua.pdf", html)
        self.assertIn("/center/files/%s" % meta["file_id"], html)
        self.assertNotIn("<img", html)
        # Tab Trung tam khong con bong bong chat.
        html = self.get("/", session_cookie,
                        query={"tab": ["center"]}).body.decode()
        self.assertNotIn('class="msg msg--owner"', html)
        # Thứ tự: tổng quan -> việc -> tài khoản -> dòng dẫn sang
        # tab Chat -> tạo việc. (v0.6.0, T3i — ĐỔI Q-T3-05: khung
        # chat rời sang tab Chat riêng.)
        order = ['<h2>Việc', '<h2>Tài khoản', 'Mở khung chat →',
                 "Tạo việc mới"]
        positions = [html.index(item) for item in order]
        self.assertEqual(positions, sorted(positions))

    def test_chat_container_and_form_outside_fragment(self):
        session_cookie, _ = self.login()
        # (v0.6.0, T3i) Khung chat o tab Chat rieng: hop chat co
        # dinh + vien/nut, o nhap NGOAI hop (khong qua fragment
        # dashboard). Tab Trung tam khong con hop chat.
        html = self.get("/", session_cookie,
                        query={"tab": ["chat"]}).body.decode()
        self.assertIn('id="center-chat-box"', html)
        self.assertIn('data-center-chat-box', html)
        self.assertIn('id="center-new-pill"', html)
        self.assertIn('id="center-scroll-bottom"', html)
        self.assertIn('class="center-chat-form"', html)
        box_start = html.index('id="center-chat-box"')
        box_end = html.index('id="center-new-pill"')
        form_pos = html.index('class="center-chat-form"')
        self.assertGreater(form_pos, box_end)
        # Form multipart + ô file + cảnh báo secret + nút Gửi.
        self.assertIn('enctype="multipart/form-data"', html)
        self.assertIn('name="file"', html)
        self.assertNotIn("Đừng tải lên file chứa mật khẩu/mã bí mật", html)
        self.assertIn(">Gửi</button>", html)
        # Textarea KHÔNG required: chỉ có file cũng gửi được.
        form_html = html[form_pos:html.index("</form>", form_pos)]
        self.assertNotIn("required", form_html)
        # Tab Trung tam: khong hop chat, khong o nhap; chi dong dan.
        center_html = self.get(
            "/", session_cookie, query={"tab": ["center"]}).body.decode()
        self.assertNotIn('id="center-chat-box"', center_html)
        self.assertNotIn('id="center-hoi-body"', center_html)
        self.assertIn("Mở khung chat →", center_html)
        # Fragment dashboard KHÔNG chứa khung chat.
        frag = self.get("/fragments/dashboard", session_cookie,
                        query={"tab": ["chat"]}).body.decode()
        self.assertNotIn("center-chat-box", frag)
        self.assertNotIn("center-hoi-body", frag)

    def test_chat_fragment_endpoint_and_chat_limit(self):
        for i in range(60):
            self.seed_message("muse-phu", "hoi", "tin %02d" % i,
                              msg_id="m-%012d" % i)
        session_cookie, _ = self.login()
        frag = self.get("/fragments/center-chat", session_cookie,
                        query={"chat_limit": ["50"]}).body.decode()
        self.assertIn("tin 59", frag)
        self.assertNotIn("tin 09", frag)
        # (v0.6.0, T3i) Khong con nut "Xem them": fragment mang the
        # meta an (has-more + oldest/newest seq) de JS tai tin cu.
        self.assertNotIn("Xem thêm tin cũ", frag)
        self.assertIn('data-chat-meta', frag)
        self.assertIn('data-has-more="true"', frag)
        self.assertIn('data-oldest-seq="11"', frag)
        self.assertIn('data-newest-seq="60"', frag)
        # chat_limit=500: hiện hết, has-more=false.
        frag = self.get("/fragments/center-chat", session_cookie,
                        query={"chat_limit": ["500"]}).body.decode()
        self.assertIn("tin 00", frag)
        self.assertNotIn("Xem thêm tin cũ", frag)
        self.assertIn('data-has-more="false"', frag)
        # chat_limit lạ -> kẹp về 50..500.
        frag = self.get("/fragments/center-chat", session_cookie,
                        query={"chat_limit": ["10"]}).body.decode()
        self.assertIn("tin 10", frag)
        self.assertNotIn("tin 09", frag)

    def test_task_detail_uses_bubbles_without_task_name_line(self):
        task_id = self.create_task(title="Việc thử")
        self.seed_message("muse-phu", "bao-cao", "Đã xong",
                          task_id=task_id)
        session_cookie, _ = self.login()
        html = self.get("/center/tasks/%s" % task_id,
                        session_cookie).body.decode()
        self.assertEqual(html.count('class="msg msg--account"'), 1)
        self.assertNotIn("msg-task", html)

    def test_account_buttons_and_secret_labels(self):
        session_cookie, _ = self.login()
        frag = self.get("/fragments/dashboard", session_cookie,
                        query={"tab": ["center"]}).body.decode()
        self.assertIn('href="/accounts/new">Thêm tài khoản</a>', frag)
        self.assertIn('href="/accounts">Quản lý tài khoản</a>', frag)
        # Có mã -> "Cấp lại mã mới"; chưa có mã -> "Cấp mã mới".
        self.assertIn("Cấp lại mã mới", frag)
        self.assertIn("Cấp mã mới", frag)

    def test_rotate_secret_wording_by_state(self):
        session_cookie, _ = self.login()
        # Chưa có mã: câu hỏi cấp lần đầu.
        resp = self.get("/center/accounts/muse-ngoai/rotate-secret",
                        session_cookie)
        self.assertEqual(resp.status, 200)
        html = resp.body.decode()
        self.assertIn("chưa có mã bí mật trung tâm. Cấp mã mới", html)
        self.assertIn("Cấp mã mới", html)
        # Đã có mã: cảnh báo mã cũ chết ngay.
        resp = self.get("/center/accounts/muse-chinh/rotate-secret",
                        session_cookie)
        html = resp.body.decode()
        self.assertIn("Cấp mã mới sẽ làm mã cũ chết ngay", html)
        self.assertIn("Cấp lại mã mới", html)


class TestUiSendFile(T3bUiFixture):
    def test_send_message_with_file_ok(self):
        session_cookie, csrf = self.login()
        resp = self.post_multipart(
            "/center/messages", session_cookie, csrf,
            [("body", "Gửi file kết quả")],
            [("file", "ket-qua.pdf", b"noi dung file")])
        self.assertEqual(resp.status, 302, resp.body[:200])
        events = self.center.read_events()
        messages = [r.get("record") for r in events
                    if r.get("kind") == "message"]
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["schema_version"], 2)
        self.assertEqual(messages[0]["file"]["file_name"], "ket-qua.pdf")
        file_id = messages[0]["file"]["file_id"]
        self.assertEqual(
            (self.root / "data" / "center" / "files" / file_id
             ).read_bytes(), b"noi dung file")
        # Audit dòng tải lên CHỈ sau khi tin đã ghi (GC-03).
        uploads = [e for e in self.audit_entries()
                   if e.get("action") == "center_file_upload"]
        self.assertEqual(len(uploads), 1)
        self.assertEqual(uploads[0]["after"]["file_id"], file_id)

    def test_send_file_only_no_body_ok(self):
        session_cookie, csrf = self.login()
        resp = self.post_multipart(
            "/center/messages", session_cookie, csrf,
            [("body", "")],
            [("file", "chi-file.pdf", b"du lieu")])
        self.assertEqual(resp.status, 302, resp.body[:200])
        messages = [r.get("record") for r in self.center.read_events()
                    if r.get("kind") == "message"]
        self.assertEqual(messages[0]["body"], "")
        self.assertEqual(messages[0]["file"]["file_name"],
                         "chi-file.pdf")

    def test_send_both_empty_rejected(self):
        session_cookie, csrf = self.login()
        resp = self.post_multipart(
            "/center/messages", session_cookie, csrf,
            [("body", "   ")], [])
        self.assertEqual(resp.status, 400)
        self.assertIn("Tin nhắn trống", resp.body.decode())
        self.assertEqual(self.center.read_events(), [])

    def test_send_multipart_without_csrf_rejected(self):
        session_cookie, _ = self.login()
        resp = self.post_multipart_no_csrf(
            "/center/messages", session_cookie,
            [("body", "xin chào")],
            [("file", "a.pdf", b"x")])
        self.assertEqual(resp.status, 403)
        self.assertEqual(self.center.read_events(), [])

    def test_send_file_too_large_rejected(self):
        session_cookie, csrf = self.login()
        big = b"x" * (center_store.MAX_FILE_BYTES + 1)
        resp = self.post_multipart(
            "/center/messages", session_cookie, csrf,
            [("body", "file to")], [("file", "lon.bin", big)])
        self.assertEqual(resp.status, 400)
        self.assertIn("quá 200 MB", resp.body.decode())
        self.assertEqual(self.center.read_events(), [])

    def test_center_chat_form_no_longer_shows_200mb_hint(self):
        session_cookie, _ = self.login()
        resp = self.get("/", session_cookie, query={"tab": ["chat"]})
        self.assertEqual(resp.status, 200)
        self.assertNotIn("Tối đa 200 MB/file", resp.body.decode())

    def test_send_file_store_full_rejected_with_warning(self):
        session_cookie, csrf = self.login()
        with mock.patch.object(center_store, "MAX_FILE_STORE_BYTES",
                               100):
            self.center.save_file("owner", "truoc.bin", b"x" * 60)
            resp = self.post_multipart(
                "/center/messages", session_cookie, csrf,
                [("body", "file nua")],
                [("file", "sau.bin", b"y" * 60)])
        self.assertEqual(resp.status, 400)
        self.assertIn("Kho file đã đầy", resp.body.decode())
        # Tin khong duoc ghi (file chua tai len duoc).
        self.assertEqual(self.center.read_events(), [])

    def test_send_file_xss_name_escaped(self):
        session_cookie, csrf = self.login()
        resp = self.post_multipart(
            "/center/messages", session_cookie, csrf,
            [("body", "")],
            [("file", "<script>alert(1)</script>.pdf", b"x")])
        self.assertEqual(resp.status, 302, resp.body[:200])
        html = self.get("/", session_cookie,
                        query={"tab": ["chat"]}).body.decode()
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_download_file_ok_and_404(self):
        meta = self.center.save_file("owner", "tai-ve.pdf", b"du lieu")
        session_cookie, _ = self.login()
        resp = self.get("/center/files/%s" % meta["file_id"],
                        session_cookie)
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.body, b"du lieu")
        self.assertEqual(resp.headers.get("Content-Type"),
                         "application/octet-stream")
        self.assertIn("attachment",
                      resp.headers.get("Content-Disposition", ""))
        self.assertEqual(resp.headers.get("X-Content-Type-Options"),
                         "nosniff")
        resp = self.get("/center/files/f-000000000000", session_cookie)
        self.assertEqual(resp.status, 404)


class TestUiChatCssJs(T3bUiFixture):
    def test_css_bubbles_sticky_file_chip(self):
        self.assertIn(".msg--owner", APP_CSS)
        self.assertIn(".msg--account", APP_CSS)
        self.assertIn("#ede7f6", APP_CSS)  # nền tím nhạt (chủ nhân)
        self.assertIn("#e3e3e2", APP_CSS)  # nền xám (tài khoản)
        self.assertIn("max-width: 85%", APP_CSS)
        # (03/12/2026 — bo goc 16px nay la token --radius-md.)
        self.assertIn("border-radius: var(--radius-md)", APP_CSS)
        self.assertIn(".center-chat-form", APP_CSS)
        self.assertIn("position: sticky", APP_CSS)
        self.assertIn("bottom: 0", APP_CSS)
        self.assertIn(".center-file-chip", APP_CSS)
        self.assertIn(".chat-form-row", APP_CSS)
        # (03/12/2026 — thiet ke MuseHub da duyet: bong mem
        # qua token --shadow-soft + bong thanh tab mobile cu;
        # khong bong ghi cung nao khac.)
        # (07/12/2026: them --shadow-top — bong huong len cua form
        # dinh day mobile; van la token, khong phai gia tri cung.)
        for line in APP_CSS.splitlines():
            if "box-shadow:" in line:
                self.assertTrue("var(--shadow-soft)" in line
                                or "var(--shadow-top)" in line
                                or "0 4px 16px" in line
                                or "box-shadow: none" in line, line)

    def test_js_autoscroll_and_file_label(self):
        # (v0.6.0, T3i) Tu cuon theo hop chat co dinh (khong con
        # window.scrollTo): polling delta after_seq + tai tin cu
        # before_seq + vien "N tin moi" + nut "Ve cuoi".
        self.assertIn("data-center-chat-box", APP_JS)
        self.assertIn("after_seq", APP_JS)
        self.assertIn("before_seq", APP_JS)
        self.assertIn("center-new-pill", APP_JS)
        self.assertIn("center-scroll-bottom", APP_JS)
        self.assertIn("scrollTop", APP_JS)
        self.assertIn("nearBottom", APP_JS)
        self.assertIn("center-hoi-file", APP_JS)

    def test_360px_chat_form_fits(self):
        # Hàng nút dùng flex, nhãn file co lại được (min-width: 0),
        # nút Gửi không co — vừa màn 360px như đợt T3 đo bằng CSS.
        self.assertIn(".chat-form-row {\n  display: flex;", APP_CSS)
        self.assertIn("min-width: 0", APP_CSS)
        self.assertIn("flex: 0 0 auto", APP_CSS)
        # Bong bóng tối đa 85% (tỉ lệ, không px cố định) nên vừa 360px.
        self.assertIn("max-width: 85%", APP_CSS)

    def test_human_file_size(self):
        self.assertEqual(ui_pages.human_file_size(11), "11 byte")
        self.assertEqual(ui_pages.human_file_size(2500), "2,4 KB")
        self.assertEqual(ui_pages.human_file_size(1024), "1 KB")
        self.assertEqual(ui_pages.human_file_size(3 * 1024 * 1024),
                         "3 MB")
        self.assertEqual(ui_pages.human_file_size(-1), "—")


# ---------------------------------------------------------------------------
# Phia Muse: center_files (upload/download) + outbox kem file_id + dau-cuoi
# ---------------------------------------------------------------------------

def _write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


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


class T3bMuseFixture(unittest.TestCase):
    """Hub that (gateway + receiver) + thu muc goc Muse tam."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="center-t3b-")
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

    def _local_file(self, name, data):
        path = self.muse_root / name
        path.write_bytes(data)
        return path


class TestCenterFilesClassify(unittest.TestCase):
    def test_classify_upload_status(self):
        cases = [
            (200, {}, ("ok", False)),
            (413, {"error": "store_full"}, ("store_full", False)),
            (413, {"error": "file_too_large"}, ("too_large", True)),
            (413, {}, ("too_large", True)),
            (400, {"error": "bad_file_name"}, ("bad_request", True)),
            (401, {}, ("auth", True)),
            (403, {}, ("auth", True)),
            (429, {}, ("retryable", False)),
            (500, {}, ("retryable", False)),
            (0, {}, ("retryable", False)),
        ]
        for status, body, expected in cases:
            self.assertEqual(
                center_files.classify_upload_status(status, body),
                expected, (status, body))

    def test_build_multipart_round_trip(self):
        body, ctype = center_files.build_multipart("ket qua.pdf",
                                                   b"\x00\x01\xff")
        fields, files = multipart.parse_multipart(body, ctype)
        self.assertEqual(files[0]["filename"], "ket qua.pdf")
        self.assertEqual(files[0]["data"], b"\x00\x01\xff")


class TestCenterFilesHttp(T3bMuseFixture):
    def test_upload_ok_real_receiver(self):
        path = self._local_file("ket-qua.pdf", b"noi dung that")
        meta, error = center_files.upload_file(
            self.muse_root, "muse-phu", path)
        self.assertIsNone(error, error)
        self.assertRegex(meta["file_id"], r"^f-[0-9a-f]{12}$")
        self.assertEqual(meta["file_name"], "ket-qua.pdf")
        self.assertEqual(meta["file_size"], 13)
        self.assertEqual(meta["sha256"],
                         hashlib.sha256(b"noi dung that").hexdigest())

    def test_upload_local_checks_no_network(self):
        empty = self._local_file("rong.bin", b"")
        meta, error = center_files.upload_file(
            self.muse_root, "muse-phu", empty)
        self.assertIsNone(meta)
        self.assertEqual(error["kind"], "bad_request")
        self.assertTrue(error["permanent"])
        big = self._local_file("lon.bin",
                               b"x" * (center_files.MAX_FILE_BYTES + 1))
        meta, error = center_files.upload_file(
            self.muse_root, "muse-phu", big)
        self.assertIsNone(meta)
        self.assertEqual((error["kind"], error["permanent"]),
                         ("too_large", True))

    def test_upload_error_kinds_via_fake_http(self):
        path = self._local_file("a.pdf", b"data")
        config = {"account_id": "muse-phu",
                  "receiver_endpoint": self.rc_base,
                  "push_secret": PUSH_PHU, "via_proxy": False}

        def fake(status, parsed):
            def _fake(url, secret, body, ctype, timeout, label):
                return status, parsed, None
            return _fake

        meta, error = center_files.upload_file(
            self.muse_root, "muse-phu", path, config=config,
            http_post_fn=fake(413, {"error": "store_full"}))
        self.assertEqual((error["kind"], error["permanent"]),
                         ("store_full", False))
        meta, error = center_files.upload_file(
            self.muse_root, "muse-phu", path, config=config,
            http_post_fn=fake(429, None))
        self.assertEqual(error["kind"], "retryable")
        meta, error = center_files.upload_file(
            self.muse_root, "muse-phu", path, config=config,
            http_post_fn=fake(401, {"error": "unauthorized"}))
        self.assertEqual(error["kind"], "auth")

    def test_download_ok_and_sha_mismatch(self):
        path = self._local_file("ket-qua.pdf", b"noi dung that")
        meta, error = center_files.upload_file(
            self.muse_root, "muse-phu", path)
        self.assertIsNone(error)
        target, error = center_files.download_file(
            self.muse_root, "muse-phu", meta["file_id"], meta["sha256"])
        self.assertIsNone(error, error)
        self.assertEqual(target.read_bytes(), b"noi dung that")
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        # Tai lai: file da co + khop sha thi dung lai, khong goi mang.
        target2, error = center_files.download_file(
            self.muse_root, "muse-phu", meta["file_id"], meta["sha256"])
        self.assertEqual(target2, target)
        # Sai sha ky vong -> bao loi, KHONG luu file lech.
        target3, error = center_files.download_file(
            self.muse_root, "muse-phu", meta["file_id"],
            "0" * 64)
        self.assertIsNone(target3)
        self.assertEqual(error["kind"], "sha_mismatch")
        # File khong ton tai -> not_found.
        target4, error = center_files.download_file(
            self.muse_root, "muse-phu", "f-000000000000", "0" * 64)
        self.assertEqual(error["kind"], "not_found")

    def test_end_to_end_upload_outbox_fetch_download(self):
        # 1. Tai file len hub.
        path = self._local_file("bao-cao.pdf", b"bao cao xong")
        meta, error = center_files.upload_file(
            self.muse_root, "muse-phu", path)
        self.assertIsNone(error)
        # 2. Tin kem file qua outbox (dedupe theo msg_id).
        row = center_outbox.enqueue_message(
            self.muse_root, "muse-phu", "bao-cao", "Xong roi",
            file_id=meta["file_id"])
        self.assertEqual(row["file_id"], meta["file_id"])
        result = center_outbox.flush(self.muse_root,
                                     account_id="muse-phu")
        self.assertEqual(result["sent"], 1, result)
        # 3. Fetcher keo feed: tin ve co metadata file.
        fetched = center_fetcher.run_cycle(
            self.muse_root, log_fn=self.logs.append,
            alert_fn=lambda k, a, d: None)
        self.assertFalse(fetched["skipped"])
        messages, _ = center_fetcher.read_jsonl(
            self.muse_root / "center_messages.jsonl")
        self.assertEqual(len(messages), 1)
        record = messages[0]["record"]
        self.assertEqual(record["kind"], "bao-cao")
        self.assertEqual(record["file"]["file_id"], meta["file_id"])
        self.assertEqual(record["file"]["sha256"], meta["sha256"])
        # 4. Tai file ve qua gateway, bytes khop sha256.
        target, error = center_files.download_file(
            self.muse_root, "muse-phu", meta["file_id"], meta["sha256"])
        self.assertIsNone(error, error)
        self.assertEqual(target.read_bytes(), b"bao cao xong")


class TestOutboxWithFile(T3bMuseFixture):
    def test_enqueue_message_file_rules(self):
        # Chi co file (body rong) -> duoc.
        row = center_outbox.enqueue_message(
            self.muse_root, "muse-phu", "hoi", "",
            file_id="f-aaaaaaaaaaaa")
        self.assertEqual(row["file_id"], "f-aaaaaaaaaaaa")
        # Vua khong body vua khong file -> ValueError.
        with self.assertRaises(ValueError):
            center_outbox.enqueue_message(
                self.muse_root, "muse-phu", "hoi", "")
        # file_id sai mau -> ValueError.
        with self.assertRaises(ValueError):
            center_outbox.enqueue_message(
                self.muse_root, "muse-phu", "hoi", "x",
                file_id="khong-dung-mau")
        # report_done kem file.
        _status, message = center_outbox.report_done(
            self.muse_root, "muse-phu", "t-aaaaaaaaaaaa", "Xong",
            file_id="f-aaaaaaaaaaaa")
        self.assertEqual(message["file_id"], "f-aaaaaaaaaaaa")

    def test_post_row_includes_file_id(self):
        captured = {}

        def fake_http(url, secret, payload, timeout, label):
            captured.update(payload)
            return 200, {"duplicate": False}, None

        config = {"account_id": "muse-phu",
                  "receiver_endpoint": self.rc_base,
                  "push_secret": PUSH_PHU}
        row = {"kind": "bao-cao", "msg_id": "m-aaaaaaaaaa31",
               "to_account": None, "task_id": None, "body": "Xong",
               "file_id": "f-aaaaaaaaaaaa"}
        status, body, error, _retry_after = center_outbox._post_row(
            None, config, row, fake_http)
        self.assertEqual(status, 200)
        self.assertEqual(captured["file_id"], "f-aaaaaaaaaaaa")
        # Tin khong file: khong gui khoa file_id.
        captured.clear()
        row2 = dict(row, file_id=None)
        center_outbox._post_row(None, config, row2, fake_http)
        self.assertNotIn("file_id", captured)

    def test_cli_file_id_message_and_report_done(self):
        code = center_outbox.main([
            "--root", str(self.muse_root), "--account-id", "muse-phu",
            "--task-id", "t-aaaaaaaaaaaa", "--message-kind", "hoi",
            "--file-id", "f-aaaaaaaaaaaa"])
        self.assertEqual(code, 0)
        rows, _total, _skipped = center_outbox.read_outbox(self.muse_root)
        self.assertEqual(rows[0][1]["file_id"], "f-aaaaaaaaaaaa")
        self.assertEqual(rows[0][1]["body"], "")
        code = center_outbox.main([
            "--root", str(self.muse_root), "--account-id", "muse-phu",
            "--task-id", "t-aaaaaaaaaaaa", "--report-done",
            "--file-id", "f-aaaaaaaaaaaa"])
        self.assertEqual(code, 0)
        rows, _total, _skipped = center_outbox.read_outbox(self.muse_root)
        self.assertEqual(len(rows), 3)  # hoi + status + bao-cao
        self.assertEqual(rows[2][1]["file_id"], "f-aaaaaaaaaaaa")


if __name__ == "__main__":
    unittest.main()
